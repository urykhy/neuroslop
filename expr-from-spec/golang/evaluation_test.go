package expr

import (
	"errors"
	"slices"
	"testing"
)

func TestEntryFailureKeepsFirstDiagnostic(t *testing.T) {
	bad, err := newProgram(func(context *EvaluationContext) int64 {
		context.fail("first helper failed")
		context.fail("later helper failed")
		return 1
	})
	if err != nil {
		t.Fatal(err)
	}
	good, err := compile("42")
	if err != nil {
		t.Fatal(err)
	}
	context := new(EvaluationContext)
	c := &Calculator{rules: []rule{{"a", good}, {"b", bad}}}
	matches, err := c.ProcessWithContext(nil, context)
	var failure *EvaluationError
	if matches != nil || !errors.As(err, &failure) || failure.RuleName != "b" || context.Diagnostic() != "first helper failed" {
		t.Fatalf("evaluate = %v, %v; diagnostic = %q", matches, err, context.Diagnostic())
	}
	c = &Calculator{rules: []rule{{"a", good}}}
	if got, err := c.ProcessWithContext(nil, context); err != nil || !slices.Equal(got, []string{"a"}) || context.Diagnostic() != "" {
		t.Fatalf("reused context: evaluate = %v, %v; diagnostic = %q", got, err, context.Diagnostic())
	}
}
