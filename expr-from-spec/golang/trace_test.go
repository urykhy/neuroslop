package expr

import (
	"errors"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestRuleTracingStopsAndResets(t *testing.T) {
	rules := map[string]string{"a": "1", "b": "p.x", "c": "1"}
	traced, err := NewCalculatorWithOptions(rules, CalculatorOptions{Trace: true})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	if _, err := traced.ProcessWithContext(nil, context); err == nil {
		t.Fatal("missing parameter unexpectedly succeeded")
	}
	lines := context.Trace()
	if len(lines) != 2 || !strings.Contains(lines[0], `rule="a" | expression="1" | result=1`) ||
		!strings.Contains(lines[1], `rule="b" | expression="p.x" | diagnostic=`) {
		t.Fatalf("failure trace = %q", lines)
	}
	params := UserParams{"p": map[string]any{"x": int64(2)}}
	if _, err := traced.ProcessWithContext(params, context); err != nil || len(context.Trace()) != 3 || strings.Contains(context.Trace()[1], "diagnostic=") {
		t.Fatalf("successful trace = %q, err=%v", context.Trace(), err)
	}
	plain, err := NewCalculator(rules)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := plain.ProcessWithContext(params, context); err != nil || len(context.Trace()) != 0 {
		t.Fatalf("untraced batch = %q, err=%v", context.Trace(), err)
	}
}

func TestTracedAndUntracedBatchesAgree(t *testing.T) {
	rules := map[string]string{
		"a": `year(now()) == 2024 and length(p.name) > 3`, "b": `length(p.name) > 3`,
		"c": `p.valid or (0 ? length(p.skipped) : year(p.time))`, "d": `length(p.later) > 0`,
	}
	for _, typed := range []bool{false, true} {
		plain, err := loadCalculator(rules, compiler{countTypedReads: typed})
		if err != nil {
			t.Fatal(err)
		}
		traced, err := loadCalculator(rules, compiler{countTypedReads: typed, options: CalculatorOptions{Trace: true}})
		if err != nil {
			t.Fatal(err)
		}
		fixed := func() time.Time { return time.Date(2024, 2, 29, 12, 34, 56, 0, time.UTC) }
		left, right := NewEvaluationContext(fixed), NewEvaluationContext(fixed)
		for i, valid := range []bool{true, false, true} {
			params := UserParams{"p": map[string]any{"name": "Alice", "valid": valid, "time": "invalid", "later": "reached"}}
			a, errA := plain.ProcessWithContext(params, left)
			b, errB := traced.ProcessWithContext(params, right)
			if !slices.Equal(a, b) || left.diagnostic != right.diagnostic || left.OperationCacheCounts() != right.OperationCacheCounts() ||
				left.typedCounts != right.typedCounts || len(left.trace) != 0 || len(right.trace) == 0 {
				t.Fatalf("batch %d differs across modes: plain=%v, %v; traced=%v, %v", i, a, errA, b, errB)
			}
			if valid && (errA != nil || errB != nil || len(a) != 4) {
				t.Fatalf("successful batch %d = %v, %v / %v", i, a, errA, errB)
			}
			if !valid {
				var first, second *EvaluationError
				if !errors.As(errA, &first) || !errors.As(errB, &second) || first.RuleName != "c" || *first != *second {
					t.Fatalf("unexpected first failure: %v / %v", errA, errB)
				}
			}
		}
	}
}

func TestUntracedWarmEntryDoesNotAllocate(t *testing.T) {
	c, err := NewCalculator(map[string]string{"a": `length(p.name) > 3`})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	context.prepare(c.slotSizes, c.opSlots)
	context.params = UserParams{"p": map[string]any{"name": "Alice"}}
	entry := c.rules[0].program.entry
	if got := testing.AllocsPerRun(100, func() { entry(context) }); got != 0 || len(context.Trace()) != 0 {
		t.Fatalf("warm untraced entry allocated %.1f and emitted %d lines", got, len(context.Trace()))
	}
}

func TestOperationTraceArgumentsCacheOrderAndBudget(t *testing.T) {
	rules := map[string]string{
		"a": `length(p.name) > 3`, "b": `length(p.name) > 3`, "c": `1 or length(p.skipped)`,
	}
	params := UserParams{"p": map[string]any{"name": "A\"B\n"}}
	c, err := NewCalculatorWithOptions(rules, CalculatorOptions{Trace: true})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	if matches, err := c.ProcessWithContext(params, context); err != nil || len(matches) != 3 || context.TraceTruncated() {
		t.Fatalf("Process = %v, %v; trace truncated=%t", matches, err, context.TraceTruncated())
	}
	trace := strings.Join(context.Trace(), "\n")
	for _, want := range []string{`args=["A\"B\n"]`, `args=[4, 3]`, `caches=[OpCache:miss, Interning.string:miss]`, `args=<skipped>`} {
		if !strings.Contains(trace, want) {
			t.Errorf("trace missing %q:\n%s", want, trace)
		}
	}
	limited, err := NewCalculatorWithOptions(rules, CalculatorOptions{Trace: true, TraceBudget: 1})
	if err != nil {
		t.Fatal(err)
	}
	if matches, err := limited.ProcessWithContext(params, context); err != nil || len(matches) != 3 || !context.TraceTruncated() ||
		len(context.Trace()) != 0 || context.OperationCacheCounts() != (OperationCacheCounts{Hits: 1, Misses: 1}) {
		t.Fatalf("limited trace changed processing: %v, %v, trace=%q", matches, err, context.Trace())
	}
	if _, err := c.ProcessWithContext(nil, context); err == nil || !strings.Contains(strings.Join(context.Trace(), "\n"), `args=[<unavailable>, <skipped>]`) {
		t.Fatalf("missing read trace = %q, err=%v", context.Trace(), err)
	}
}
