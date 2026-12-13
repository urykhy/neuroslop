package expr

import (
	"errors"
	"slices"
	"testing"
)

func TestTypedBypassAgreesAndDoesNotProbe(t *testing.T) {
	for _, shared := range []bool{false, true} {
		batch := typedCacheBatch(shared)
		var reference EvaluationError
		for _, bypass := range []bool{false, true} {
			checkTypedCacheBatch(t, batch, shared, bypass)
			c, err := loadCalculator(batch.rules, compiler{bypassOperation: true, bypassTyped: bypass})
			if err != nil {
				t.Fatal(err)
			}
			_, err = c.Process(nil)
			var failure *EvaluationError
			if !errors.As(err, &failure) || failure.RuleName != "a" {
				t.Fatalf("first failure = %v", err)
			}
			if !bypass {
				reference = *failure
			} else if *failure != reference {
				t.Fatalf("bypass changes failure: %v vs %v", failure, reference)
			}
		}
	}
}

func TestTypedReadsHitAndResetAcrossBatches(t *testing.T) {
	c, err := loadCalculator(map[string]string{
		"a": `length(p.name) > 3`, "b": `p.name == "Alice"`, "c": `0 and length(p.skipped)`,
	}, compiler{countTypedReads: true})
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	for i, name := range []string{"Alice", "John"} {
		want := [][]string{{"a", "b"}, {"a"}}[i]
		got, err := c.ProcessWithContext(UserParams{"p": map[string]any{"name": name}}, context)
		if err != nil || !slices.Equal(got, want) || context.typedCounts != (typedReadCounts{hits: 1, misses: 1, lookups: 1}) {
			t.Fatalf("batch for %q = %v, %v; counts=%+v", name, got, err, context.typedCounts)
		}
	}
}

func TestFailedTypedReadDoesNotPopulateSlot(t *testing.T) {
	compile := compiler{countTypedReads: true}
	p, err := compile.compile("p.x")
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	context.prepare(compile.layout.sizes(), 0)
	p.entry(context)
	if context.diagnostic == "" || context.integers[0].valid {
		t.Fatal("failed read populated its slot or lost its diagnostic")
	}
	context.diagnostic = ""
	context.params = UserParams{"p": map[string]any{"x": int64(55)}}
	if got := p.entry(context); got != 55 || context.typedCounts != (typedReadCounts{misses: 2, lookups: 2}) {
		t.Fatalf("retried read = %d; counts=%+v", got, context.typedCounts)
	}
}
