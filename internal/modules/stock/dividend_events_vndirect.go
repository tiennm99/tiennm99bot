package stock

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	vndirectEventsDefaultURL = "https://api-finfo.vndirect.com.vn"
	vndirectEventsPath       = "/v4/events"
	vndirectEventsPageSize   = 100
	vndirectEventsMaxPages   = 20
	vndirectEventsTimeout    = 5 * time.Second
	vndirectErrorBodyLimit   = 512

	// vndirectProviderIDPrefix keeps VNDirect event IDs apart from the numeric
	// SSI IDs that older retained history is keyed by.
	vndirectProviderIDPrefix = "vnd-"
	vndirectLocaleSuffix     = ".VN"
)

// VNDirectEventProvider reads corporate actions from VNDirect's undocumented
// public finfo endpoint. It is isolated behind DividendEventProvider and
// StockEventProvider because VNDirect does not publish a compatibility or
// availability guarantee for this endpoint.
type VNDirectEventProvider struct {
	HTTP    *http.Client // Optional; nil uses a shared client with vndirectEventsTimeout.
	BaseURL string       // Optional VNDirect finfo API base override.

	defaultOnce   sync.Once
	defaultClient *http.Client
}

type vndirectEventsResponse struct {
	Data        []vndirectEvent `json:"data"`
	CurrentPage int             `json:"currentPage"`
	TotalPages  int             `json:"totalPages"`
}

type vndirectEvent struct {
	ID             string      `json:"id"`
	Code           string      `json:"code"`
	Type           string      `json:"type"`
	TypeDesc       string      `json:"typeDesc"`
	Note           string      `json:"note"`
	Dividend       json.Number `json:"dividend"`
	Ratio          json.Number `json:"ratio"`
	DisclosureDate string      `json:"disclosureDate"`
	EffectiveDate  string      `json:"effectiveDate"`
	ExpiredDate    string      `json:"expiredDate"`
	ActualDate     string      `json:"actualDate"`
}

func (p *VNDirectEventProvider) httpClient() *http.Client {
	if p.HTTP != nil {
		return p.HTTP
	}
	p.defaultOnce.Do(func() {
		p.defaultClient = &http.Client{Timeout: vndirectEventsTimeout}
	})
	return p.defaultClient
}

func (p *VNDirectEventProvider) endpoint() string {
	baseURL := strings.TrimRight(strings.TrimSpace(p.BaseURL), "/")
	if baseURL == "" {
		baseURL = vndirectEventsDefaultURL
	}
	return baseURL + vndirectEventsPath
}

// FetchDividendEvents returns cash dividends (DIVIDEND) and share dividends
// (STOCKDIV), sorted by disclosure day. VNDirect discloses by calendar day, so
// PublishedAt is the start of that Asia/Saigon day; callers filter the exact
// interval.
func (p *VNDirectEventProvider) FetchDividendEvents(ctx context.Context, symbol string, after, through time.Time) ([]DividendEvent, error) {
	symbol, err := validateEventFetch(symbol, after, through, "stock: dividend symbol is empty", "stock: invalid dividend event range")
	if err != nil {
		return nil, err
	}
	rawEvents, err := p.fetchEvents(ctx, symbol, "DIVIDEND,STOCKDIV", after, through, "dividend")
	if err != nil {
		return nil, err
	}
	events := make([]DividendEvent, 0, len(rawEvents))
	for _, raw := range rawEvents {
		if event, ok := p.normalizeDividend(raw, symbol); ok {
			events = append(events, event)
		}
	}
	sort.Slice(events, func(i, j int) bool {
		if events[i].PublishedAt.Equal(events[j].PublishedAt) {
			return events[i].ProviderID < events[j].ProviderID
		}
		return events[i].PublishedAt.Before(events[j].PublishedAt)
	})
	return events, nil
}

// FetchStockEvents returns every displayable VNDirect corporate action
// disclosed from after's Asia/Saigon day through through. It is separate from
// FetchDividendEvents so read-only listing cannot relax dividend validation.
func (p *VNDirectEventProvider) FetchStockEvents(ctx context.Context, symbol string, after, through time.Time) ([]StockEvent, error) {
	symbol, err := validateEventFetch(symbol, after, through, "stock: event symbol is empty", "stock: invalid stock event range")
	if err != nil {
		return nil, err
	}
	rawEvents, err := p.fetchEvents(ctx, symbol, "", after, through, "event")
	if err != nil {
		return nil, err
	}
	lowerBound := startOfSaigonDay(after)
	events := make([]StockEvent, 0, len(rawEvents))
	for _, raw := range rawEvents {
		event, ok := p.copyStockEvent(raw, symbol)
		if !ok || event.cursorAt.Before(lowerBound) || event.cursorAt.After(through) {
			continue
		}
		events = append(events, event)
	}
	sort.Slice(events, func(i, j int) bool {
		if events[i].cursorAt.Equal(events[j].cursorAt) {
			return events[i].ID < events[j].ID
		}
		return events[i].cursorAt.Before(events[j].cursorAt)
	})
	return events, nil
}

func validateEventFetch(symbol string, after, through time.Time, emptyErr, rangeErr string) (string, error) {
	symbol = strings.ToUpper(strings.TrimSpace(symbol))
	if symbol == "" {
		return "", errors.New(emptyErr)
	}
	if after.IsZero() || through.IsZero() || !through.After(after) {
		return "", errors.New(rangeErr)
	}
	return symbol, nil
}

// fetchEvents reads every page of Vietnamese-locale events for symbol whose
// disclosure day falls in [after, through], deduplicated by event ID. types is
// a comma-separated VNDirect type filter; empty means all types.
func (p *VNDirectEventProvider) fetchEvents(ctx context.Context, symbol, types string, after, through time.Time, kind string) ([]vndirectEvent, error) {
	filters := []string{
		"code:" + symbol,
		"locale:VN",
		"disclosureDate:gte:" + after.In(saigonLocation).Format(time.DateOnly),
		"disclosureDate:lte:" + through.In(saigonLocation).Format(time.DateOnly),
	}
	if types != "" {
		filters = append(filters, "type:"+types)
	}
	query := strings.Join(filters, "~")

	seen := make(map[string]struct{})
	events := make([]vndirectEvent, 0)
	totalPages := 1
	for page := 1; page <= totalPages; page++ {
		if page > vndirectEventsMaxPages {
			return nil, fmt.Errorf("stock: VNDirect %s response exceeds %d pages", kind, vndirectEventsMaxPages)
		}
		body, err := p.fetchPage(ctx, query, page)
		if err != nil {
			return nil, fmt.Errorf("stock: fetch VNDirect %s page %d: %w", kind, page, err)
		}
		if body.TotalPages > vndirectEventsMaxPages {
			return nil, fmt.Errorf("stock: VNDirect %s response has %d pages, maximum is %d", kind, body.TotalPages, vndirectEventsMaxPages)
		}
		if body.TotalPages > totalPages {
			totalPages = body.TotalPages
		}
		for _, raw := range body.Data {
			id := strings.TrimSpace(raw.ID)
			if _, ok := seen[id]; ok || id == "" {
				continue
			}
			seen[id] = struct{}{}
			events = append(events, raw)
		}
	}
	return events, nil
}

func (p *VNDirectEventProvider) fetchPage(ctx context.Context, query string, page int) (vndirectEventsResponse, error) {
	values := url.Values{}
	values.Set("q", query)
	values.Set("sort", "disclosureDate:asc")
	values.Set("size", strconv.Itoa(vndirectEventsPageSize))
	values.Set("page", strconv.Itoa(page))
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, p.endpoint()+"?"+values.Encode(), nil)
	if err != nil {
		return vndirectEventsResponse{}, err
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", "Mozilla/5.0 (compatible; tiennm99bot)")
	resp, err := p.httpClient().Do(req)
	if err != nil {
		return vndirectEventsResponse{}, err
	}
	defer func() { _ = resp.Body.Close() }()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		snippet, _ := io.ReadAll(io.LimitReader(resp.Body, vndirectErrorBodyLimit))
		return vndirectEventsResponse{}, fmt.Errorf("VNDirect status %d body %q", resp.StatusCode, strings.TrimSpace(string(snippet)))
	}
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return vndirectEventsResponse{}, fmt.Errorf("read VNDirect response: %w", err)
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var body vndirectEventsResponse
	if err := decoder.Decode(&body); err != nil {
		return vndirectEventsResponse{}, fmt.Errorf("decode VNDirect response: %w", err)
	}
	if body.Data == nil {
		return vndirectEventsResponse{}, errors.New("VNDirect response has no data field")
	}
	if body.CurrentPage != 0 && body.CurrentPage != page {
		return vndirectEventsResponse{}, fmt.Errorf("VNDirect returned page %d for request page %d", body.CurrentPage, page)
	}
	return body, nil
}

// normalizeDividend maps one VNDirect row. VNDirect's effectiveDate is the
// ex-right date and it has no record-date field, so Record date is the next
// weekday after it (T+2 settlement puts Record date one trading day after the
// ex-right date; public holidays are not known here). Payment date is
// actualDate, falling back to expiredDate for cash dividends.
func (p *VNDirectEventProvider) normalizeDividend(raw vndirectEvent, requestedSymbol string) (DividendEvent, bool) {
	symbol := strings.ToUpper(strings.TrimSpace(raw.Code))
	providerID, ok := vndirectProviderID(raw.ID)
	if symbol != requestedSymbol || !ok {
		return DividendEvent{}, false
	}
	publishedAt, ok := parseVNDirectDate(raw.DisclosureDate)
	if !ok {
		return DividendEvent{}, false
	}
	exDate, ok := parseVNDirectOptionalDate(raw.EffectiveDate)
	if !ok {
		return DividendEvent{}, false
	}
	paymentDate, ok := parseVNDirectOptionalDate(raw.ActualDate)
	if !ok {
		return DividendEvent{}, false
	}
	event := DividendEvent{
		ProviderID: providerID, Symbol: symbol,
		PublishedAt: publishedAt, ExDate: exDate, RecordDate: nextWeekday(exDate),
		Title: strings.TrimSpace(raw.Note), SourceURL: p.eventSourceURL(raw.ID),
	}
	switch strings.ToUpper(strings.TrimSpace(raw.Type)) {
	case "DIVIDEND":
		value, ok := positiveWholeNumber(raw.Dividend.String())
		if !ok {
			return DividendEvent{}, false
		}
		if paymentDate.IsZero() {
			if paymentDate, ok = parseVNDirectOptionalDate(raw.ExpiredDate); !ok {
				return DividendEvent{}, false
			}
		}
		event.Kind = DividendKindCash
		event.VNDPerShare = value
	case "STOCKDIV":
		owned, newShares, ok := percentShareRatio(raw.Ratio.String())
		if !ok {
			return DividendEvent{}, false
		}
		event.Kind = DividendKindShares
		event.OwnedShares, event.NewShares = owned, newShares
	default:
		return DividendEvent{}, false
	}
	event.PaymentDate = paymentDate
	return event, true
}

func (p *VNDirectEventProvider) copyStockEvent(raw vndirectEvent, requestedSymbol string) (StockEvent, bool) {
	symbol := strings.ToUpper(strings.TrimSpace(raw.Code))
	if symbol != requestedSymbol {
		return StockEvent{}, false
	}
	cursorAt, ok := parseVNDirectDate(raw.DisclosureDate)
	if !ok {
		return StockEvent{}, false
	}
	return StockEvent{
		ID:             strings.TrimSpace(raw.ID),
		Symbol:         symbol,
		Type:           strings.TrimSpace(raw.Type),
		TypeDesc:       strings.TrimSpace(raw.TypeDesc),
		Note:           strings.TrimSpace(raw.Note),
		DisclosureDate: formatVNDirectDate(raw.DisclosureDate),
		EffectiveDate:  formatVNDirectDate(raw.EffectiveDate),
		ExpiredDate:    formatVNDirectDate(raw.ExpiredDate),
		ActualDate:     formatVNDirectDate(raw.ActualDate),
		Dividend:       raw.Dividend.String(),
		Ratio:          raw.Ratio.String(),
		SourceURL:      p.eventSourceURL(raw.ID),
		cursorAt:       cursorAt,
	}, true
}

// vndirectProviderID turns "126355.VN" into "vnd-126355", which fits
// dividendEventIDPattern and cannot collide with an SSI event ID.
func vndirectProviderID(id string) (string, bool) {
	base := strings.TrimSuffix(strings.TrimSpace(id), vndirectLocaleSuffix)
	providerID := vndirectProviderIDPrefix + base
	if base == "" || !dividendEventIDPattern.MatchString(providerID) {
		return "", false
	}
	return providerID, true
}

func (p *VNDirectEventProvider) eventSourceURL(id string) string {
	values := url.Values{}
	values.Set("q", "id:"+strings.TrimSpace(id))
	return p.endpoint() + "?" + values.Encode()
}

func parseVNDirectDate(value string) (time.Time, bool) {
	parsed, err := time.ParseInLocation(time.DateOnly, strings.TrimSpace(value), saigonLocation)
	return parsed, err == nil
}

func parseVNDirectOptionalDate(value string) (time.Time, bool) {
	if strings.TrimSpace(value) == "" {
		return time.Time{}, true
	}
	return parseVNDirectDate(value)
}

// formatVNDirectDate shows a date as dd/mm/yyyy, keeping unparseable text as is.
func formatVNDirectDate(value string) string {
	if parsed, ok := parseVNDirectDate(value); ok {
		return parsed.Format("02/01/2006")
	}
	return strings.TrimSpace(value)
}

// nextWeekday returns the first Monday-to-Friday day after value, or zero.
func nextWeekday(value time.Time) time.Time {
	if value.IsZero() {
		return time.Time{}
	}
	next := value.AddDate(0, 0, 1)
	for next.Weekday() == time.Saturday || next.Weekday() == time.Sunday {
		next = next.AddDate(0, 0, 1)
	}
	return next
}

func positiveWholeNumber(value string) (int64, bool) {
	ratio, ok := new(big.Rat).SetString(strings.TrimSpace(value))
	if !ok || ratio.Sign() <= 0 || !ratio.IsInt() || !ratio.Num().IsInt64() {
		return 0, false
	}
	return ratio.Num().Int64(), true
}

// percentShareRatio reads VNDirect's ratio as new shares per 100 owned shares
// and returns an exact owned:new pair in lowest terms, e.g. "15" -> 20:3.
func percentShareRatio(value string) (owned, newShares int64, ok bool) {
	percent, parsed := new(big.Rat).SetString(strings.TrimSpace(value))
	if !parsed || percent.Sign() <= 0 {
		return 0, 0, false
	}
	ratio := new(big.Rat).Quo(percent, big.NewRat(100, 1))
	if !ratio.Num().IsInt64() || !ratio.Denom().IsInt64() {
		return 0, 0, false
	}
	return ratio.Denom().Int64(), ratio.Num().Int64(), true
}
