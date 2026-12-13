package expr

import (
	"fmt"
	"runtime"
	"slices"
	"testing"
)

// Keep these in sync with SPEC.md and benchmarks/calculator_fixture.hpp.
func fixtureRules() map[string]string {
	return map[string]string{
		"expr1":  `user.age >= 18 and user.active == 1`,
		"expr2":  `user.role == "admin"`,
		"expr3":  `length(user.name) > 3`,
		"expr4":  `substr(user.email, 0, 5) == "admin"`,
		"expr5":  `event.time > "2023-01-01 00:00:00"`,
		"expr6":  `event.time + 3600 >= "2023-10-01 13:00:00"`,
		"expr7":  `year(event.time) == 2023 and month(event.time) == 10`,
		"expr8":  `datetimeDiff(event.end_time, event.start_time) > 60`,
		"expr9":  `user.role == "super" or user.role == "admin"`,
		"expr10": `not (user.status == "banned") and user.score > 50`,
		"expr11": `(user.role == "admin" or user.score > 90) and year(event.time) == 2023 and length(user.name) < 20`,
		"expr12": `user.tier != "free"`,
	}
}

func fixtureParams() UserParams {
	return UserParams{
		"user": map[string]any{
			"age": int64(25), "active": int64(1), "role": "admin", "name": "Alice", "email": "admin@example.com",
			"status": "active", "score": int64(85), "tier": "premium",
		},
		"event": map[string]any{
			"time": "2023-10-01 12:00:00", "start_time": "2023-10-01 10:00:00", "end_time": "2023-10-01 12:30:00",
		},
	}
}

var fixtureMatches = []string{"expr1", "expr10", "expr11", "expr12", "expr2", "expr3", "expr4", "expr5", "expr6", "expr7", "expr8", "expr9"}

func BenchmarkRuleLoad(b *testing.B) {
	for _, count := range []int{12, 120} {
		b.Run(fmt.Sprint(count), func(b *testing.B) {
			base, rules := fixtureRules(), fixtureRules()
			for i := 1; i < count/len(base); i++ {
				for name, source := range base {
					rules[fmt.Sprintf("%s-%d", name, i)] = source
				}
			}
			validation, err := NewCalculator(rules)
			if err != nil {
				b.Fatal(err)
			}
			matches, err := validation.Process(fixtureParams())
			if err != nil || len(matches) != count || count == 12 && !slices.Equal(matches, fixtureMatches) {
				b.Fatalf("fixture validation: got %v, %v; want %d matches", matches, err, count)
			}
			b.ReportAllocs()
			for b.Loop() {
				calculator, err := NewCalculator(rules)
				if err != nil {
					b.Fatal(err)
				}
				runtime.KeepAlive(calculator)
			}
		})
	}
}

func validateCalculatorSweep(t testing.TB, warm bool, options compiler) {
	t.Helper()
	options.countTypedReads = true
	calculator, err := loadCalculator(fixtureRules(), options)
	if err != nil {
		t.Fatal(err)
	}
	params := fixtureParams()
	context := new(EvaluationContext)
	calculator.prepare(context)
	if warm {
		matches, err := calculator.evaluatePrepared(params, context)
		if err != nil || !slices.Equal(matches, fixtureMatches) {
			t.Fatalf("priming = %v, %v; want %v", matches, err, fixtureMatches)
		}
	}
	beforeOp, beforeTyped := context.OperationCacheCounts(), context.typedCounts
	matches, err := calculator.evaluatePrepared(params, context)
	if err != nil || !slices.Equal(matches, fixtureMatches) {
		t.Fatalf("sweep = %v, %v; want %v", matches, err, fixtureMatches)
	}
	if options.bypassOperation {
		if context.OperationCacheCounts() != (OperationCacheCounts{}) {
			t.Fatal("bypassed sweep probed the operation cache")
		}
		return
	}
	op, typed := context.OperationCacheCounts(), context.typedCounts
	op = OperationCacheCounts{Hits: op.Hits - beforeOp.Hits, Misses: op.Misses - beforeOp.Misses}
	typed = typedReadCounts{hits: typed.hits - beforeTyped.hits, misses: typed.misses - beforeTyped.misses, lookups: typed.lookups - beforeTyped.lookups}
	wantOp, wantTyped := OperationCacheCounts{Hits: 3, Misses: 12}, typedReadCounts{hits: 5, misses: 11, lookups: 11}
	if warm {
		wantOp, wantTyped = OperationCacheCounts{Hits: 15}, typedReadCounts{hits: 3}
	}
	if op != wantOp || typed != wantTyped {
		t.Fatalf("sweep warm=%t: op=%+v typed=%+v; want %+v and %+v", warm, op, typed, wantOp, wantTyped)
	}
	if !warm {
		calculator.prepare(context)
		if context.OperationCacheCounts() != (OperationCacheCounts{}) || context.typedCounts != (typedReadCounts{}) ||
			len(context.utcParsed)+len(context.utcFormatted)+len(context.substrings) != 0 {
			t.Fatal("cold reset retained batch state")
		}
	}
}

func TestCalculatorBenchmarkFixture(t *testing.T) {
	validateCalculatorSweep(t, true, compiler{})
	validateCalculatorSweep(t, false, compiler{})
}

func benchmarkCalculatorSweep(b *testing.B, warm bool, options compiler) {
	b.Helper()
	validateCalculatorSweep(b, warm, options)
	calculator, err := loadCalculator(fixtureRules(), options)
	if err != nil {
		b.Fatal(err)
	}
	params := fixtureParams()
	context := new(EvaluationContext)
	calculator.prepare(context)
	if warm {
		matches, err := calculator.evaluatePrepared(params, context)
		if err != nil || !slices.Equal(matches, fixtureMatches) {
			b.Fatalf("priming = %v, %v; want %v", matches, err, fixtureMatches)
		}
		b.ReportAllocs()
		for b.Loop() {
			matches, _ := calculator.evaluatePrepared(params, context)
			runtime.KeepAlive(matches)
		}
	} else {
		b.ReportAllocs()
		for b.Loop() {
			matches, _ := calculator.evaluatePrepared(params, context)
			runtime.KeepAlive(matches)
			calculator.prepare(context)
		}
	}
}

func BenchmarkCalculator(b *testing.B) {
	b.Run("warm:1", func(b *testing.B) { benchmarkCalculatorSweep(b, true, compiler{}) })
	b.Run("cold:1", func(b *testing.B) { benchmarkCalculatorSweep(b, false, compiler{}) })
}

type batchCase struct {
	rules    map[string]string
	params   UserParams
	expected []string
}

func stringUTCBatch() batchCase {
	return batchCase{
		rules: map[string]string{
			"a1": `length(p.name) > 3`, "a2": `length(p.name) > 3`, "a3": `length(p.name) > 3`,
			"b1": `year(p.time) == 2024`, "b2": `year(p.time) == 2024`, "b3": `year(p.time) == 2024`,
			"c1": `like(p.name,"Al%")`, "c2": `like(p.name,"Al%")`, "c3": `like(p.name,"Al%")`,
		},
		params:   UserParams{"p": map[string]any{"name": "Alice", "time": "2024-02-29 12:34:56"}},
		expected: []string{"a1", "a2", "a3", "b1", "b2", "b3", "c1", "c2", "c3"},
	}
}

func benchmarkPublicBatch(b *testing.B, c *Calculator, batch batchCase, reuse bool) {
	b.Helper()
	context := new(EvaluationContext)
	if got, err := c.ProcessWithContext(batch.params, context); err != nil || !slices.Equal(got, batch.expected) {
		b.Fatalf("batch validation = %v, %v; want %v", got, err, batch.expected)
	}
	b.ReportAllocs()
	if reuse {
		for b.Loop() {
			matches, _ := c.ProcessWithContext(batch.params, context)
			runtime.KeepAlive(matches)
		}
	} else {
		for b.Loop() {
			matches, _ := c.Process(batch.params)
			runtime.KeepAlive(matches)
		}
	}
	b.ReportMetric(float64(b.N*len(batch.rules))/b.Elapsed().Seconds(), "rules/s")
}

func BenchmarkPublicBatch(b *testing.B) {
	fixture := batchCase{fixtureRules(), fixtureParams(), fixtureMatches}
	numeric := batchCase{
		rules: map[string]string{
			"a": `p.a >= 1`, "b": `p.b < 2`, "c": `p.c == 3`, "d": `p.d > 4`, "e": `p.e != 5`, "f": `p.f == 6`,
		},
		params: UserParams{"p": map[string]any{
			"a": int64(1), "b": int64(2), "c": int64(3), "d": int64(4), "e": int64(6), "f": int64(6),
		}},
		expected: []string{"a", "c", "e", "f"},
	}
	for _, row := range []struct {
		name  string
		batch batchCase
		reuse bool
	}{
		{"fixture_fresh", fixture, false}, {"fixture_reused", fixture, true},
		{"numeric_low_reuse", numeric, true}, {"string_utc_high_reuse", stringUTCBatch(), true},
	} {
		b.Run(row.name, func(b *testing.B) {
			c, err := NewCalculator(row.batch.rules)
			if err != nil {
				b.Fatal(err)
			}
			if row.name == "fixture_reused" {
				context := new(EvaluationContext)
				changed := fixtureParams()
				user := changed["user"].(map[string]any)
				user["age"], user["role"] = int64(16), "guest"
				if _, err := c.ProcessWithContext(fixture.params, context); err != nil {
					b.Fatal(err)
				}
				want := []string{"expr10", "expr12", "expr3", "expr4", "expr5", "expr6", "expr7", "expr8"}
				if got, err := c.ProcessWithContext(changed, context); err != nil || !slices.Equal(got, want) {
					b.Fatalf("changed fixture = %v, %v; want %v", got, err, want)
				}
			}
			benchmarkPublicBatch(b, c, row.batch, row.reuse)
		})
	}
}

func typedCacheBatch(shared bool) batchCase {
	peer := "p.owner"
	if shared {
		peer = "p.name"
	}
	return batchCase{
		rules:    map[string]string{"a": `length(p.name) > 3`, "b": peer + ` == "Alice"`},
		params:   UserParams{"p": map[string]any{"name": "Alice", "owner": "Alice"}},
		expected: []string{"a", "b"},
	}
}

func checkTypedCacheBatch(t testing.TB, batch batchCase, shared, bypass bool) {
	t.Helper()
	counted, err := loadCalculator(batch.rules, compiler{bypassOperation: true, bypassTyped: bypass, countTypedReads: true})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	want := typedReadCounts{lookups: 2}
	if !bypass {
		want.misses = 2
		if shared {
			want = typedReadCounts{hits: 1, misses: 1, lookups: 1}
		}
	}
	got, err := counted.ProcessWithContext(batch.params, context)
	if err != nil || !slices.Equal(got, batch.expected) || context.typedCounts != want || context.OperationCacheCounts() != (OperationCacheCounts{}) {
		t.Fatalf("typed validation = %v, %v; counts=%+v want %+v", got, err, context.typedCounts, want)
	}
}

func BenchmarkTypedCache(b *testing.B) {
	for _, row := range []struct {
		name           string
		shared, bypass bool
	}{{"high_enabled", true, false}, {"high_bypassed", true, true}, {"low_enabled", false, false}, {"low_bypassed", false, true}} {
		b.Run(row.name, func(b *testing.B) {
			batch := typedCacheBatch(row.shared)
			checkTypedCacheBatch(b, batch, row.shared, row.bypass)
			c, err := loadCalculator(batch.rules, compiler{bypassOperation: true, bypassTyped: row.bypass})
			if err != nil {
				b.Fatal(err)
			}
			benchmarkPublicBatch(b, c, batch, true)
		})
	}
}

func BenchmarkOperationCache(b *testing.B) {
	for _, row := range []struct {
		name         string
		high, bypass bool
	}{{"high_enabled", true, false}, {"high_bypassed", true, true}, {"low_enabled", false, false}, {"low_bypassed", false, true}} {
		b.Run(row.name, func(b *testing.B) {
			batch := stringUTCBatch()
			if !row.high {
				batch.rules["a2"], batch.rules["a3"] = `length(p.name) >= 4`, `length(p.name) < 20`
				batch.rules["b2"], batch.rules["b3"] = `year(p.time) >= 2024`, `year(p.time) < 2025`
				batch.rules["c2"], batch.rules["c3"] = `like(p.name,"A%")`, `like(p.name,"Alice")`
			}
			c, err := loadCalculator(batch.rules, compiler{bypassOperation: row.bypass})
			if err != nil {
				b.Fatal(err)
			}
			want := OperationCacheCounts{}
			if !row.bypass {
				want.Misses = 9
				if row.high {
					want = OperationCacheCounts{Hits: 6, Misses: 3}
				}
			}
			context := new(EvaluationContext)
			if _, err := c.ProcessWithContext(batch.params, context); err != nil || context.OperationCacheCounts() != want {
				b.Fatalf("operation validation = %+v, %v; want %+v", context.OperationCacheCounts(), err, want)
			}
			benchmarkPublicBatch(b, c, batch, true)
		})
	}
}

func BenchmarkOperationCacheWarm(b *testing.B) {
	b.Run("enabled", func(b *testing.B) { benchmarkCalculatorSweep(b, true, compiler{}) })
	b.Run("bypassed", func(b *testing.B) { benchmarkCalculatorSweep(b, true, compiler{bypassOperation: true}) })
}

func BenchmarkTraceBatch(b *testing.B) {
	batch := batchCase{fixtureRules(), fixtureParams(), fixtureMatches}
	for _, trace := range []bool{false, true} {
		b.Run(fmt.Sprintf("trace=%t", trace), func(b *testing.B) {
			c, err := NewCalculatorWithOptions(batch.rules, CalculatorOptions{Trace: trace})
			if err != nil {
				b.Fatal(err)
			}
			context := new(EvaluationContext)
			if _, err := c.ProcessWithContext(batch.params, context); err != nil || (len(context.Trace()) != 0) != trace || context.TraceTruncated() {
				b.Fatalf("trace validation: %d lines, truncated=%t, err=%v", len(context.Trace()), context.TraceTruncated(), err)
			}
			benchmarkPublicBatch(b, c, batch, true)
		})
	}
}
