package expr

import (
	"errors"
	"slices"
	"testing"
)

func TestCacheModesPreserveMatchesAndFirstFailure(t *testing.T) {
	rules := map[string]string{
		"a": `substr(p.name,0,2) == "Al"`, "b": `substr(p.name,0,2) != "zz"`,
		"c": `length(p.name) > 3`, "d": `length(p.name) > 3`,
		"e": `p.valid or length(p.missing) > length(p.later)`,
	}
	valid := UserParams{"p": map[string]any{"name": "Alice", "valid": true}}
	invalid := UserParams{"p": map[string]any{"name": "Alice", "valid": false}}
	var reference EvaluationError
	for _, traced := range []bool{false, true} {
		for _, typedBypass := range []bool{false, true} {
			for _, opBypass := range []bool{false, true} {
				c, err := loadCalculator(rules, compiler{bypassOperation: opBypass, bypassTyped: typedBypass,
					countTypedReads: true, options: CalculatorOptions{Trace: traced}})
				if err != nil {
					t.Fatal(err)
				}
				context := new(EvaluationContext)
				matches, err := c.ProcessWithContext(valid, context)
				if err != nil || !slices.Equal(matches, []string{"a", "b", "c", "d", "e"}) || len(context.substrings) != 1 {
					t.Fatalf("valid batch = %v, %v; substring entries=%d", matches, err, len(context.substrings))
				}
				counts := OperationCacheCounts{Hits: 1, Misses: 3}
				if opBypass {
					counts = OperationCacheCounts{}
				}
				if context.OperationCacheCounts() != counts || (typedBypass && context.typedCounts.hits+context.typedCounts.misses != 0) {
					t.Fatalf("invalid cache counts: op=%+v typed=%+v", context.OperationCacheCounts(), context.typedCounts)
				}
				matches, err = c.ProcessWithContext(invalid, context)
				var failure *EvaluationError
				if matches != nil || !errors.As(err, &failure) || failure.RuleName != "e" {
					t.Fatalf("first failure = %v, %v", matches, err)
				}
				if reference.RuleName == "" {
					reference = *failure
				} else if *failure != reference {
					t.Fatalf("failure changed across cache modes: %v vs %v", failure, reference)
				}
			}
		}
	}
}

func TestOperationTriStateAndReset(t *testing.T) {
	c := new(EvaluationContext)
	c.prepare([kindCount]int{}, 2)
	if got := c.operations.probe(0); got != operationMiss {
		t.Fatalf("initial probe = %v", got)
	}
	c.storeOperation(0, 0)
	c.storeOperation(1, 1)
	c.fail("do not cache failures")
	c.storeOperation(0, 1)
	if a, b := c.operations.probe(0), c.operations.probe(1); a != operationFalse || b != operationTrue {
		t.Fatalf("expected false and true, got %v and %v", a, b)
	}
	if got := c.OperationCacheCounts(); got != (OperationCacheCounts{Hits: 2, Misses: 1}) {
		t.Fatalf("counts = %+v", got)
	}
	c.prepare([kindCount]int{}, 2)
	if got := c.operations.probe(0); got != operationMiss || c.OperationCacheCounts() != (OperationCacheCounts{Misses: 1}) {
		t.Fatalf("reset probe = %v, counts = %+v", got, c.OperationCacheCounts())
	}
}

func TestOperationCacheSkipsOperandsAndResets(t *testing.T) {
	c, err := loadCalculator(map[string]string{
		"a": `length(p.name) > 3`, "b": `(length(p.name)) > 3`, "c": `0 and length(p.skipped) > 1`,
	}, compiler{countTypedReads: true})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	for i, value := range []string{"Alice", "Jo"} {
		want := [][]string{{"a", "b"}, nil}[i]
		got, err := c.ProcessWithContext(UserParams{"p": map[string]any{"name": value}}, context)
		if err != nil || !slices.Equal(got, want) || context.OperationCacheCounts() != (OperationCacheCounts{Hits: 1, Misses: 1}) ||
			context.typedCounts != (typedReadCounts{misses: 1, lookups: 1}) {
			t.Fatalf("batch for %q = %v, %v; op=%+v typed=%+v", value, got, err, context.OperationCacheCounts(), context.typedCounts)
		}
	}
}

func TestOperationCacheSeparatesOperatorsAndIgnoresFailures(t *testing.T) {
	c, err := NewCalculator(map[string]string{
		"a": `p.x == "Alice"`, "b": `p.x != "Alice"`, "c": `p.n == 1`,
		"d": `year(p.x) == 2024`, "e": `like(p.x,"x!q","!")`,
	})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	for _, value := range []string{"Alice", "2024-02-29 12:34:56"} {
		got, err := c.ProcessWithContext(UserParams{"p": map[string]any{"x": value, "n": true}}, context)
		if got != nil || err == nil || context.operations.values[0] == context.operations.values[1] {
			t.Fatalf("batch for %q = %v, %v; slots=%v", value, got, err, context.operations.values)
		}
		if failed := context.operations.values[3]; failed != operationMiss || value == "Alice" && context.operations.values[2] != operationMiss {
			t.Fatalf("failure mistakenly cached: %v", context.operations.values)
		}
	}
}
