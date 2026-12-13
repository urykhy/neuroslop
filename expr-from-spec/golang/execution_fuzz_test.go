package expr

import (
	"errors"
	"math"
	"slices"
	"strings"
	"testing"
	"time"
)

func fuzzParams(text string, n int64, floating float64, mode uint8) UserParams {
	if mode&7 == 1 {
		return nil
	}
	if mode&7 == 2 {
		return UserParams{"p": text}
	}
	name, date, _ := strings.Cut(text, "\n")
	input := map[string]any{"name": name, "time": date, "n": n, "x": floating}
	if mode&7 == 3 {
		delete(input, "name")
	}
	return UserParams{"p": input}
}

func fuzzEvaluators(t testing.TB, rules map[string]string) (plain, traced *Calculator) {
	t.Helper()
	plain, a := loadCalculator(rules, compiler{countTypedReads: true})
	traced, b := loadCalculator(rules, compiler{countTypedReads: true, options: CalculatorOptions{Trace: true}})
	if a != nil || b != nil {
		var left, right *LoadError
		if !errors.As(a, &left) || !errors.As(b, &right) || left.Error() != right.Error() {
			t.Fatalf("load parity failure: %v / %v", a, b)
		}
	}
	return plain, traced
}

func checkExecutionFuzz(t *testing.T, plain, traced *Calculator, changed UserParams) {
	t.Helper()
	clock := func() time.Time { return time.Date(2024, 2, 29, 12, 34, 56, 0, time.UTC) }
	left, right := NewEvaluationContext(clock), NewEvaluationContext(clock)
	for _, params := range []UserParams{
		{"p": map[string]any{"name": "Alice", "time": "2024-02-29 12:34:56", "n": int64(0), "x": 1.5}}, changed,
	} {
		a, errA := plain.ProcessWithContext(params, left)
		b, errB := traced.ProcessWithContext(params, right)
		if errA != nil || errB != nil {
			var first, second *EvaluationError
			if !errors.As(errA, &first) || !errors.As(errB, &second) || *first != *second || a != nil || b != nil {
				t.Fatalf("evaluation error parity failure: %v / %v", errA, errB)
			}
		}
		if !slices.Equal(a, b) || left.diagnostic != right.diagnostic || left.operations.counts != right.operations.counts ||
			left.typedCounts != right.typedCounts || len(left.trace) != 0 {
			t.Fatalf("result or cache parity failure: %v / %v", a, b)
		}
	}
}

func FuzzFixedExecution(f *testing.F) {
	plain, traced := fuzzEvaluators(f, map[string]string{
		"a": `0 and length(p.skipped)`, "b": `p.n >= 0 or double(p.x) < 0`,
		"c": `year(p.time) == year(now())`, "d": `substr(p.name,0,2) == "Al"`,
		"e": `like(p.name,"Al%")`, "f": `like(p.name,"Al%")`,
	})
	if plain == nil {
		f.Fatal("fixed rules failed to load")
	}
	f.Add("Alice\n2024-02-29 12:34:56", int64(math.MaxInt64), 1.1, uint8(0))
	f.Add("A\"B\\C\ninvalid", int64(math.MinInt64), math.Inf(1), uint8(0))
	f.Add("", int64(0), math.NaN(), uint8(1))
	f.Fuzz(func(t *testing.T, text string, n int64, x float64, mode uint8) {
		if len(text) > 1024 {
			t.Skip()
		}
		checkExecutionFuzz(t, plain, traced, fuzzParams(text, n, x, mode))
	})
}

func FuzzExpressionExecution(f *testing.F) {
	f.Add(`1 or length(p.skipped)`, "", int64(0), 0.0, uint8(1))
	f.Add(`like(p.name,"x!q","!")`, "x", int64(0), 0.0, uint8(0))
	f.Add(`datetimeDiff(p.time,now()) > 0`, "Alice\n1970-01-01 00:00:00", int64(0), 0.0, uint8(0))
	f.Add(`p.n == 9223372036854775807 and double(p.x) != 0`, "", int64(math.MaxInt64), math.Inf(-1), uint8(0))
	f.Fuzz(func(t *testing.T, source, text string, n int64, x float64, mode uint8) {
		if len(source) > 512 || len(text) > 1024 {
			t.Skip()
		}
		plain, traced := fuzzEvaluators(t, map[string]string{"a": source, "b": source})
		if plain != nil {
			checkExecutionFuzz(t, plain, traced, fuzzParams(text, n, x, mode))
		}
	})
}
