package expr

import (
	"slices"
	"testing"
	"time"
)

func TestUTCFieldsValidateGregorianText(t *testing.T) {
	checkResults(t, map[string]int64{
		`day_of_month("2024-02-29 12:34:56")`: 29, `hours("0000-02-29 12:34:56")`: 12,
		`minutes("2000-02-29 12:34:56")`: 34, `seconds("9999-12-31 23:59:59")`: 59,
		`"1900-02-29 00:00:00" < "1901-01-01 00:00:00"`: 1,
	})
	for _, source := range []string{
		`year("1900-02-29 12:34:56")`, `hour("2024-02-29 24:34:56")`, `month("2024/02-29 12:34:56")`,
		`day("2024-02- 9 12:34:56")`, `second("2024-02-29 12:34:60")`,
	} {
		c, err := NewCalculator(map[string]string{"a": source})
		if err != nil {
			t.Fatal(err)
		}
		if _, err := c.Process(nil); err == nil {
			t.Errorf("evaluate(%q) unexpectedly succeeded", source)
		}
	}
}

func TestUTCArithmetic(t *testing.T) {
	checkResults(t, map[string]int64{
		`datetimeDiff("1970-01-01 00:00:00","1970-01-01 00:00:00")`: 0,
		`"1970-01-01 00:00:00" + 1 == "1970-01-01 00:00:01"`:        1,
		`"0000-01-01 00:00:00" - 0 == "0000-01-01 00:00:00"`:        1,
	})
	params := UserParams{"p": map[string]any{"time": "1970-01-01 00:00:00", "next": "1970-01-01 00:01:00"}}
	c, err := NewCalculator(map[string]string{
		"forward": `p.time + 60 == p.next`, "reverse": `60 + p.time == p.next`, "diff": `p.next - p.time == 60`,
	})
	if err != nil {
		t.Fatal(err)
	}
	if got, err := c.Process(params); err != nil || len(got) != 3 {
		t.Fatalf("Process = %v, %v; want all matches", got, err)
	}
	for _, source := range []string{
		`length("0000-01-01 00:00:00" - 1)`, `length("9999-12-31 23:59:59" + 1)`, `length(p.time - -9223372036854775808)`,
	} {
		c, err := NewCalculator(map[string]string{"a": source})
		if err != nil {
			t.Fatal(err)
		}
		if _, err := c.Process(params); err == nil {
			t.Errorf("evaluate(%q) unexpectedly succeeded", source)
		}
	}
}

func TestClockIsLazyAndSampledOncePerBatch(t *testing.T) {
	samples := 0
	context := NewEvaluationContext(func() time.Time {
		samples++
		return time.Date(2024, 2, 29, 12, 34, 55+samples, 0, time.UTC)
	})
	c, err := NewCalculator(map[string]string{
		"a": `substr(now(),5,5) == "02-29"`, "b": `current_datetime == now`,
		"c": `seconds(current_datetime()) == 56`, "d": `0 and length(now())`,
	})
	if err != nil {
		t.Fatal(err)
	}
	for i, want := range [][]string{{"a", "b", "c"}, {"a", "b"}} {
		if got, err := c.ProcessWithContext(nil, context); err != nil || !slices.Equal(got, want) || samples != i+1 {
			t.Fatalf("batch %d = %v, %v; samples=%d, want %v and %d samples", i, got, err, samples, want, i+1)
		}
	}
	skipped, err := NewCalculator(map[string]string{"a": `0 and year(now())`})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := skipped.ProcessWithContext(nil, context); err != nil || samples != 2 {
		t.Fatalf("skipped batch sampled clock or failed: samples=%d, err=%v", samples, err)
	}
}

func TestUTCCachesReuseAndReset(t *testing.T) {
	c := new(EvaluationContext)
	for i := 0; i < 2; i++ {
		if got := readUTC(c, "1970-01-01 00:00:00").Unix(); got != 0 {
			t.Fatalf("epoch = %d; want zero", got)
		}
		if text := formatUTC(c, 0); text != "1970-01-01 00:00:00" {
			t.Fatalf("formatted epoch zero = %q", text)
		}
	}
	if got := readUTC(c, "bad"); !got.IsZero() || c.diagnostic == "" {
		t.Fatal("invalid timestamp did not fail")
	}
	if len(c.utcParsed) != 1 || len(c.utcFormatted) != 1 {
		t.Fatalf("cache sizes = %d, %d; want one each", len(c.utcParsed), len(c.utcFormatted))
	}
	c.prepare([kindCount]int{}, 0)
	if len(c.utcParsed) != 0 || len(c.utcFormatted) != 0 {
		t.Fatal("UTC entries survived reset")
	}
	if got := formatUTC(c, maxUTCEpoch+1); got != "" || c.diagnostic == "" || len(c.utcFormatted) != 0 {
		t.Fatal("invalid epoch did not fail without insertion")
	}
}
