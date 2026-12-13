// Package expr implements the Go expression calculator described in SPEC.md.
package expr

import (
	"math"
	"strconv"
	"strings"
)

func runtimeString(text string) string {
	if i := strings.IndexByte(text, 0); i >= 0 {
		return text[:i]
	}
	return text
}

// UserParams maps source names to input values. A source used in an expression
// must be an object represented by map[string]any. Use int64 for exact integer
// values and float64 for floating-point values. Inputs must not be mutated
// during evaluation.
type UserParams map[string]any

type paramRead struct {
	name, source, key string
	slot              int
}

func newParamRead(name string) paramRead {
	source, key, _ := strings.Cut(name, ".")
	return paramRead{name: name, source: source, key: key}
}

func (r paramRead) lookup(context *EvaluationContext) (any, bool) {
	source, ok := context.params[r.source]
	if !ok {
		context.fail("missing source for parameter " + r.name)
		return nil, false
	}
	object, ok := source.(map[string]any)
	if !ok || object == nil {
		context.fail("non-object source for parameter " + r.name)
		return nil, false
	}
	value, ok := object[r.key]
	if !ok {
		context.fail("missing parameter " + r.name)
	}
	return value, ok
}

func intFromFloat(value float64) (int64, bool) {
	value = math.Trunc(value)
	if !(value >= -0x1p63 && value < 0x1p63) {
		return 0, false
	}
	return int64(value), true
}

func (r paramRead) integer(context *EvaluationContext) int64 {
	value, ok := r.lookup(context)
	if !ok {
		return 0
	}
	switch v := value.(type) {
	case int64:
		return v
	case bool:
		if v {
			return 1
		}
		return 0
	case float64:
		if result, valid := intFromFloat(v); valid {
			return result
		}
	}
	context.fail("invalid integer parameter " + r.name)
	return 0
}

func (r paramRead) floating(context *EvaluationContext) float64 {
	value, ok := r.lookup(context)
	if !ok {
		return 0
	}
	switch v := value.(type) {
	case int64:
		return float64(v)
	case bool:
		return float64(condition(v))
	case float64:
		if !math.IsNaN(v) && !math.IsInf(v, 0) {
			return v
		}
	}
	context.fail("invalid double parameter " + r.name)
	return 0
}

func (r paramRead) text(context *EvaluationContext) string {
	value, ok := r.lookup(context)
	if !ok {
		return ""
	}
	switch v := value.(type) {
	case string:
		return runtimeString(v)
	case bool:
		return strconv.FormatBool(v)
	case int64:
		return strconv.FormatInt(v, 10) + ".000000"
	case float64:
		if !math.IsNaN(v) && !math.IsInf(v, 0) {
			return strconv.FormatFloat(v, 'f', 6, 64)
		}
	}
	context.fail("invalid string parameter " + r.name)
	return ""
}
