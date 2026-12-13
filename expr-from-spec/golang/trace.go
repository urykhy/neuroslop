package expr

import (
	"fmt"
	"strconv"
	"strings"
)

// Trace returns trace lines from the last batch. They may include input values.
// Treat the returned slice as read-only; it is valid until the context is reused.
func (c *EvaluationContext) Trace() []string { return c.trace }

// TraceTruncated reports that the last batch exhausted its trace budget.
func (c *EvaluationContext) TraceTruncated() bool { return c.traceTruncated }

func (c *EvaluationContext) traceCharge(size int) bool {
	if c.traceTruncated {
		return false
	}
	if size > c.traceRemaining {
		c.traceTruncated = true
		return false
	}
	c.traceRemaining -= size
	return true
}

func (c *EvaluationContext) traceLine(line string) {
	if c.traceCharge(len(line) + 1) {
		c.trace = append(c.trace, line)
	}
}

func (c *EvaluationContext) traceEvent(event string) {
	if c.traceCharge(len(event) + 1) {
		c.traceEvents = append(c.traceEvents, event)
	}
}

func (c *EvaluationContext) traceBegin() int {
	if c.traceStart != 0 {
		start := c.traceStart - 1
		c.traceStart = 0
		return start
	}
	return len(c.traceEvents)
}

func (c *EvaluationContext) traceCaches(start int) string {
	return " | caches=[" + strings.Join(c.traceEvents[start:], ", ") + "]"
}

func traceValue(value any) string {
	if text, ok := value.(string); ok {
		return strconv.Quote(text)
	}
	return fmt.Sprint(value)
}

func (c *EvaluationContext) traceOperation(name, args string, result any, start int) {
	if c.traceTruncated {
		return
	}
	outcome := " | result=" + traceValue(result)
	if c.diagnostic != "" {
		outcome = " | diagnostic=" + strconv.Quote(c.diagnostic)
	}
	c.traceLine("expression=" + strconv.Quote(name) + " | args=" + args + outcome + c.traceCaches(start))
}

func traceRule(name, source string, entry intEntry) intEntry {
	return func(context *EvaluationContext) int64 {
		start := len(context.traceEvents)
		result := entry(context)
		if !context.traceTruncated {
			summary := ""
			if context.diagnostic != "" {
				summary = fmt.Sprintf("rule=%q | expression=%q | diagnostic=%q", name, source, context.diagnostic)
			} else {
				summary = fmt.Sprintf("rule=%q | expression=%q | result=%d", name, source, result)
			}
			context.traceLine(summary + context.traceCaches(start))
		}
		clear(context.traceEvents[start:])
		context.traceEvents = context.traceEvents[:start]
		return result
	}
}

func unaryOperation[T, Out any](c *compiler, name string, read func(*EvaluationContext) T, apply func(*EvaluationContext, T) Out) func(*EvaluationContext) Out {
	if !c.options.Trace {
		return func(context *EvaluationContext) (result Out) {
			value := read(context)
			if context.diagnostic == "" {
				return apply(context, value)
			}
			return result
		}
	}
	return func(context *EvaluationContext) (result Out) {
		start := context.traceBegin()
		value := read(context)
		arg := "<unavailable>"
		if context.diagnostic == "" {
			result = apply(context, value)
			if !context.traceTruncated {
				arg = traceValue(value)
			}
		}
		context.traceOperation(name, "["+arg+"]", result, start)
		return result
	}
}

func binaryOperation[L, R, Out any](c *compiler, name string, left func(*EvaluationContext) L, right func(*EvaluationContext) R,
	apply func(*EvaluationContext, L, R) Out) func(*EvaluationContext) Out {
	if !c.options.Trace {
		return combine(left, right, apply)
	}
	return func(context *EvaluationContext) (result Out) {
		start := context.traceBegin()
		argA, argB := "<unavailable>", "<skipped>"
		a := left(context)
		if context.diagnostic == "" {
			if !context.traceTruncated {
				argA = traceValue(a)
			}
			argB = "<unavailable>"
			b := right(context)
			if context.diagnostic == "" {
				if !context.traceTruncated {
					argB = traceValue(b)
				}
				result = apply(context, a, b)
			}
		}
		context.traceOperation(name, "["+argA+", "+argB+"]", result, start)
		return result
	}
}
