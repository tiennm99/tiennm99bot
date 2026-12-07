package stock

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

func vndirectTestServer(t *testing.T, pages map[int]string) (*httptest.Server, func() []url.Values) {
	t.Helper()
	var mu sync.Mutex
	requests := make([]url.Values, 0)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != vndirectEventsPath {
			t.Errorf("path = %q, want %q", r.URL.Path, vndirectEventsPath)
		}
		mu.Lock()
		requests = append(requests, r.URL.Query())
		mu.Unlock()
		page, _ := strconv.Atoi(r.URL.Query().Get("page"))
		body, ok := pages[page]
		if !ok {
			http.Error(w, `{"error":"no page"}`, http.StatusNotFound)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = fmt.Fprint(w, body)
	}))
	t.Cleanup(server.Close)
	return server, func() []url.Values {
		mu.Lock()
		defer mu.Unlock()
		return append([]url.Values(nil), requests...)
	}
}

func TestVNDirectDividendProviderPaginatesDeduplicatesFiltersAndNormalizes(t *testing.T) {
	t.Parallel()
	server, requests := vndirectTestServer(t, map[int]string{
		1: `{"currentPage":1,"totalPages":2,"data":[
			{"id":"100.VN","code":"TCB","type":"DIVIDEND","note":"Cash dividend","dividend":1500.0,"ratio":15.0,"disclosureDate":"2026-06-11","effectiveDate":"2026-06-19","expiredDate":"2026-06-30","actualDate":"2026-06-30"},
			{"id":"101.VN","code":"TCB","type":"POLL","note":"Shareholder poll","disclosureDate":"2026-06-11","effectiveDate":"2026-06-20"},
			{"id":"102.VN","code":"ACB","type":"DIVIDEND","note":"Wrong symbol","dividend":500,"disclosureDate":"2026-06-11","effectiveDate":"2026-06-20"}
		]}`,
		2: `{"currentPage":2,"totalPages":2,"data":[
			{"id":"100.VN","code":"TCB","type":"DIVIDEND","note":"duplicate","dividend":999,"disclosureDate":"2026-06-11"},
			{"id":"103.VN","code":"TCB","type":"STOCKDIV","note":"Trả cổ tức, tỷ lệ 100:15","ratio":15.0,"disclosureDate":"2026-06-12","effectiveDate":"2026-06-26","expiredDate":"2026-06-29"},
			{"id":"104.VN","code":"TCB","type":"DIVIDEND","note":"bad value","dividend":1.5,"disclosureDate":"2026-06-11"},
			{"id":"105.VN","code":"TCB","type":"DIVIDEND","note":"bad date","dividend":100,"disclosureDate":"11/06/2026"},
			{"id":"bad id!.VN","code":"TCB","type":"DIVIDEND","note":"bad id","dividend":100,"disclosureDate":"2026-06-11"}
		]}`,
	})
	provider := &VNDirectEventProvider{HTTP: server.Client(), BaseURL: server.URL}
	after := time.Date(2026, 6, 10, 12, 0, 0, 0, saigonLocation)
	through := time.Date(2026, 6, 12, 12, 0, 0, 0, saigonLocation)
	events, err := provider.FetchDividendEvents(context.Background(), " tcb ", after, through)
	if err != nil {
		t.Fatalf("FetchDividendEvents: %v", err)
	}
	if len(events) != 2 {
		t.Fatalf("events = %+v, want cash and shares", events)
	}
	day := func(d int) time.Time { return time.Date(2026, 6, d, 0, 0, 0, 0, saigonLocation) }
	cash := events[0]
	if cash.ProviderID != "vnd-100" || cash.Kind != DividendKindCash || cash.VNDPerShare != 1500 || cash.Symbol != "TCB" ||
		!cash.PublishedAt.Equal(day(11)) || !cash.ExDate.Equal(day(19)) || !cash.RecordDate.Equal(day(22)) || !cash.PaymentDate.Equal(day(30)) ||
		cash.Title != "Cash dividend" || !strings.Contains(cash.SourceURL, "id%3A100.VN") {
		t.Fatalf("cash = %+v", cash)
	}
	shares := events[1]
	if shares.ProviderID != "vnd-103" || shares.Kind != DividendKindShares || shares.OwnedShares != 20 || shares.NewShares != 3 ||
		!shares.ExDate.Equal(day(26)) || !shares.RecordDate.Equal(day(29)) || !shares.PaymentDate.IsZero() {
		t.Fatalf("shares = %+v", shares)
	}

	got := requests()
	if len(got) != 2 {
		t.Fatalf("requests = %d, want 2", len(got))
	}
	if q := got[0].Get("q"); q != "code:TCB~locale:VN~disclosureDate:gte:2026-06-10~disclosureDate:lte:2026-06-12~type:DIVIDEND,STOCKDIV" {
		t.Fatalf("q = %q", q)
	}
	if got[1].Get("page") != "2" || got[0].Get("size") != strconv.Itoa(vndirectEventsPageSize) {
		t.Fatalf("paging = %v", got)
	}
}

func TestVNDirectCashDividendFallsBackToExpiredDateForPayment(t *testing.T) {
	t.Parallel()
	server, _ := vndirectTestServer(t, map[int]string{
		1: `{"currentPage":1,"totalPages":1,"data":[
			{"id":"7.VN","code":"FPT","type":"DIVIDEND","dividend":1000,"disclosureDate":"2026-11-19","effectiveDate":"2026-11-27","expiredDate":"2026-12-10"}
		]}`,
	})
	provider := &VNDirectEventProvider{HTTP: server.Client(), BaseURL: server.URL}
	events, err := provider.FetchDividendEvents(context.Background(), "FPT",
		time.Date(2026, 11, 1, 0, 0, 0, 0, saigonLocation), time.Date(2026, 12, 7, 0, 0, 0, 0, saigonLocation))
	if err != nil || len(events) != 1 {
		t.Fatalf("events = %+v, err = %v", events, err)
	}
	// 27/11/2026 is a Friday, so Record date skips the weekend.
	if !events[0].RecordDate.Equal(time.Date(2026, 11, 30, 0, 0, 0, 0, saigonLocation)) ||
		!events[0].PaymentDate.Equal(time.Date(2026, 12, 10, 0, 0, 0, 0, saigonLocation)) {
		t.Fatalf("event = %+v", events[0])
	}
}

func TestVNDirectStockEventsIncludeAllTypesFilterAndOrder(t *testing.T) {
	t.Parallel()
	server, requests := vndirectTestServer(t, map[int]string{
		1: `{"currentPage":1,"totalPages":1,"data":[
			{"id":"2.VN","code":"TCB","type":"DIVIDEND","typeDesc":"Cổ tức bằng tiền","note":"Cash","dividend":700.0,"ratio":7.0,"disclosureDate":"2026-07-21","effectiveDate":"2026-07-30"},
			{"id":"1.VN","code":"TCB","type":"MEETING","typeDesc":"ĐHĐCĐ","note":"AGM","disclosureDate":"2026-07-20"},
			{"id":"3.VN","code":"TCB","type":"POLL","note":"Too old","disclosureDate":"2026-07-10"},
			{"id":"4.VN","code":"ACB","type":"POLL","note":"Wrong symbol","disclosureDate":"2026-07-21"},
			{"id":"5.VN","code":"TCB","type":"POLL","note":"No date"}
		]}`,
	})
	provider := &VNDirectEventProvider{HTTP: server.Client(), BaseURL: server.URL}
	after := time.Date(2026, 7, 20, 15, 0, 0, 0, saigonLocation)
	through := time.Date(2026, 7, 23, 15, 0, 0, 0, saigonLocation)
	events, err := provider.FetchStockEvents(context.Background(), "tcb", after, through)
	if err != nil {
		t.Fatalf("FetchStockEvents: %v", err)
	}
	if len(events) != 2 || events[0].ID != "1.VN" || events[1].ID != "2.VN" {
		t.Fatalf("events = %+v", events)
	}
	if e := events[1]; e.Type != "DIVIDEND" || e.TypeDesc != "Cổ tức bằng tiền" || e.Dividend != "700.0" || e.Ratio != "7.0" ||
		e.DisclosureDate != "21/07/2026" || e.EffectiveDate != "30/07/2026" || e.ExpiredDate != "" {
		t.Fatalf("event = %+v", e)
	}
	if q := requests()[0].Get("q"); strings.Contains(q, "type:") {
		t.Fatalf("stock events must not filter by type: %q", q)
	}
}

func TestVNDirectProviderErrors(t *testing.T) {
	t.Parallel()
	ctx := context.Background()
	after := time.Date(2026, 6, 10, 0, 0, 0, 0, saigonLocation)
	through := after.Add(24 * time.Hour)

	missingPage, _ := vndirectTestServer(t, map[int]string{
		1: `{"currentPage":1,"totalPages":2,"data":[]}`,
	})
	provider := &VNDirectEventProvider{HTTP: missingPage.Client(), BaseURL: missingPage.URL}
	if _, err := provider.FetchDividendEvents(ctx, "TCB", after, through); err == nil || !strings.Contains(err.Error(), "VNDirect status 404") {
		t.Fatalf("missing page err = %v", err)
	}
	if _, err := provider.FetchStockEvents(ctx, "TCB", after, through); err == nil {
		t.Fatal("stock events must fail when a page fails")
	}

	tooMany, _ := vndirectTestServer(t, map[int]string{
		1: fmt.Sprintf(`{"currentPage":1,"totalPages":%d,"data":[]}`, vndirectEventsMaxPages+1),
	})
	provider = &VNDirectEventProvider{HTTP: tooMany.Client(), BaseURL: tooMany.URL}
	if _, err := provider.FetchDividendEvents(ctx, "TCB", after, through); err == nil || !strings.Contains(err.Error(), "maximum") {
		t.Fatalf("excessive pages err = %v", err)
	}

	noData, _ := vndirectTestServer(t, map[int]string{1: `{"error":"bad"}`})
	provider = &VNDirectEventProvider{HTTP: noData.Client(), BaseURL: noData.URL}
	if _, err := provider.FetchDividendEvents(ctx, "TCB", after, through); err == nil || !strings.Contains(err.Error(), "no data") {
		t.Fatalf("no data err = %v", err)
	}

	if _, err := provider.FetchDividendEvents(ctx, " ", after, through); err == nil {
		t.Fatal("empty symbol must fail")
	}
	if _, err := provider.FetchDividendEvents(ctx, "TCB", through, after); err == nil {
		t.Fatal("reversed range must fail")
	}
	if _, err := provider.FetchStockEvents(ctx, "TCB", time.Time{}, through); err == nil {
		t.Fatal("zero range must fail")
	}
}

func TestPercentShareRatioAndNextWeekday(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		in             string
		owned, newOnes int64
		ok             bool
	}{
		{"15", 20, 3, true}, {"50.0", 2, 1, true}, {"12.5", 8, 1, true}, {"0", 0, 0, false}, {"-5", 0, 0, false}, {"", 0, 0, false},
	} {
		owned, newOnes, ok := percentShareRatio(tc.in)
		if owned != tc.owned || newOnes != tc.newOnes || ok != tc.ok {
			t.Errorf("percentShareRatio(%q) = %d:%d %v", tc.in, owned, newOnes, ok)
		}
	}
	friday := time.Date(2026, 11, 27, 0, 0, 0, 0, saigonLocation)
	if got := nextWeekday(friday); got.Weekday() != time.Monday {
		t.Fatalf("nextWeekday(friday) = %v", got)
	}
	if got := nextWeekday(friday.AddDate(0, 0, -1)); got.Weekday() != time.Friday {
		t.Fatalf("nextWeekday(thursday) = %v", got)
	}
	if !nextWeekday(time.Time{}).IsZero() {
		t.Fatal("zero date must stay zero")
	}
}
