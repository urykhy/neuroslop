package expr

import (
	"fmt"
	"time"
)

// EvaluationError identifies the first rule that failed during evaluation.
type EvaluationError struct {
	RuleName   string
	Diagnostic string
}

func (e *EvaluationError) Error() string { return fmt.Sprintf("rule %q: %s", e.RuleName, e.Diagnostic) }

// EvaluationContext owns mutable state for one caller's evaluations.
// Use a separate context in each concurrent call.
type EvaluationContext struct {
	diagnostic     string
	params         UserParams
	clock          func() time.Time
	now            string
	integers       []typedSlot[int64]
	doubles        []typedSlot[float64]
	strings        []typedSlot[string]
	typedCounts    typedReadCounts
	operations     operationCache
	utcParsed      map[string]time.Time
	utcFormatted   map[int64]string
	substrings     map[substringKey]string
	trace          []string
	traceEvents    []string
	traceRemaining int
	traceTruncated bool
	traceStart     int
}

// NewEvaluationContext creates a context with an optional clock override.
// A nil clock uses time.Now. Clock results are sampled lazily once per batch.
func NewEvaluationContext(clock func() time.Time) *EvaluationContext {
	return &EvaluationContext{clock: clock}
}

// Diagnostic returns the first failure in the last evaluation, or an empty string.
func (c *EvaluationContext) Diagnostic() string { return c.diagnostic }

func (c *EvaluationContext) prepare(sizes [kindCount]int, operations int) {
	c.diagnostic = ""
	c.now = ""
	c.integers = resetSlots(c.integers, sizes[integerKind])
	c.doubles = resetSlots(c.doubles, sizes[doubleKind])
	c.strings = resetSlots(c.strings, sizes[stringKind])
	c.typedCounts = typedReadCounts{}
	c.operations.reset(operations)
	clear(c.utcParsed)
	clear(c.utcFormatted)
	clear(c.substrings)
	clear(c.trace)
	c.trace = c.trace[:0]
	clear(c.traceEvents)
	c.traceEvents = c.traceEvents[:0]
	c.traceTruncated = false
	c.traceStart = 0
}

func (c *EvaluationContext) fail(message string) {
	if c.diagnostic == "" {
		c.diagnostic = message
	}
}
