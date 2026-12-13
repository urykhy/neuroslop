package expr_test

import (
	"errors"
	"slices"
	"strings"
	"sync"
	"testing"

	"example.com/expr"
)

func TestCalculatorOwnsSortedNamedRules(t *testing.T) {
	definitions := map[string]string{"z": "1", "a": "-1", "m": "0"}
	c, err := expr.NewCalculator(definitions)
	if err != nil {
		t.Fatal(err)
	}
	definitions["a"] = "@"
	for i := 0; i < 2; i++ {
		got, err := c.Process(nil)
		if err != nil || !slices.Equal(got, []string{"a", "z"}) {
			t.Fatalf("Process = %v, %v; want [a z]", got, err)
		}
	}
}

func TestProcessWithContextStopsAndCanBeReused(t *testing.T) {
	c, err := expr.NewCalculator(map[string]string{"a": "1", "b": "p.missing", "c": "q.missing"})
	if err != nil {
		t.Fatal(err)
	}
	context := new(expr.EvaluationContext)
	got, err := c.ProcessWithContext(nil, context)
	var failure *expr.EvaluationError
	if got != nil || !errors.As(err, &failure) || failure.RuleName != "b" || !strings.Contains(context.Diagnostic(), "p.missing") {
		t.Fatalf("ProcessWithContext = %v, %v; diagnostic = %q", got, err, context.Diagnostic())
	}
	params := expr.UserParams{"p": map[string]any{"missing": true}, "q": map[string]any{"missing": false}}
	if got, err := c.ProcessWithContext(params, context); err != nil || !slices.Equal(got, []string{"a", "b"}) || context.Diagnostic() != "" {
		t.Fatalf("repaired batch = %v, %v; diagnostic = %q", got, err, context.Diagnostic())
	}
}

func TestCalculatorConcurrentContexts(t *testing.T) {
	c, err := expr.NewCalculator(map[string]string{"a": "p.enabled"})
	if err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	for _, enabled := range []bool{false, true} {
		wg.Add(1)
		go func() {
			defer wg.Done()
			context := new(expr.EvaluationContext)
			params := expr.UserParams{"p": map[string]any{"enabled": enabled}}
			for i := 0; i < 50; i++ {
				got, err := c.ProcessWithContext(params, context)
				if err != nil || (len(got) == 1) != enabled {
					t.Errorf("enabled=%t: ProcessWithContext = %v, %v", enabled, got, err)
					return
				}
			}
		}()
	}
	wg.Wait()
}

func TestCalculatorHandlesEmptyAndNonIdentifierNames(t *testing.T) {
	for _, test := range []struct {
		definitions map[string]string
		want        []string
	}{
		{nil, nil},
		{map[string]string{"rule with spaces": "1"}, []string{"rule with spaces"}},
	} {
		c, err := expr.NewCalculator(test.definitions)
		if err != nil {
			t.Fatal(err)
		}
		if got, err := c.Process(nil); err != nil || !slices.Equal(got, test.want) {
			t.Errorf("Process = %v, %v; want %v", got, err, test.want)
		}
	}
}

func TestCalculatorDoesNotPublishPartialRules(t *testing.T) {
	c, err := expr.NewCalculator(map[string]string{"a": "1", "b": "1 2"})
	var load *expr.LoadError
	if c != nil || !errors.As(err, &load) || load.RuleName != "b" {
		t.Fatalf("NewCalculator = %v, %v; want load error for b and no calculator", c, err)
	}
}
