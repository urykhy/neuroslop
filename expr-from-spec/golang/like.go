package expr

import (
	"strings"
	"unicode/utf8"
)

func (c *compiler) lowerLike(args []expression) (lowered, error) {
	var reads [3]stringEntry
	var children [3]lowered
	for i, arg := range args {
		value, err := c.lowerText(arg)
		if err != nil {
			return lowered{}, err
		}
		reads[i] = value.text
		children[i] = value
	}
	n := len(args)
	evaluate := func(context *EvaluationContext) int64 {
		var values [3]string
		for i := 0; i < n; i++ {
			values[i] = reads[i](context)
			if context.diagnostic != "" {
				return 0
			}
		}
		return condition(like(context, values[0], values[1], values[2]))
	}
	if c.options.Trace {
		evaluate = func(context *EvaluationContext) (result int64) {
			start := context.traceBegin()
			var values [3]string
			args := [3]string{"<skipped>", "<skipped>", "<skipped>"}
			for i := 0; i < n; i++ {
				values[i] = reads[i](context)
				if context.diagnostic != "" {
					args[i] = "<unavailable>"
					break
				}
				if !context.traceTruncated {
					args[i] = traceValue(values[i])
				}
			}
			if context.diagnostic == "" {
				result = condition(like(context, values[0], values[1], values[2]))
			}
			context.traceOperation("like", "["+strings.Join(args[:n], ", ")+"]", result, start)
			return result
		}
	}
	value := c.identify(lowered{integer: evaluate}, "like", "", children[:n]...)
	value.integer = c.cachePredicate(value.identity, "like", value.integer)
	return value, nil
}

func codePoint(s string) string {
	_, size := utf8.DecodeRuneInString(s)
	return s[:size]
}

func like(context *EvaluationContext, value, pattern, escape string) bool {
	if escape != "" && codePoint(escape) != escape {
		context.fail("LIKE escape must be one code point")
		return false
	}
	for p := 0; p < len(pattern); {
		token := codePoint(pattern[p:])
		p += len(token)
		if token == escape {
			next := codePoint(pattern[p:])
			if next != "%" && next != "_" && next != escape {
				context.fail("invalid LIKE pattern escape")
				return false
			}
			p += len(next)
		}
	}

	i, p := 0, 0
	retryValue, retryPattern := 0, -1
	for i < len(value) || p < len(pattern) {
		if p < len(pattern) {
			token := codePoint(pattern[p:])
			end := p + len(token)
			escaped := token == escape
			if escaped {
				token = codePoint(pattern[end:])
				end += len(token)
			}
			if !escaped && token == "%" {
				retryValue, retryPattern = i, end
				p = end
				continue
			}
			point := codePoint(value[i:])
			if point != "" && (point == token || !escaped && token == "_") {
				i += len(point)
				p = end
				continue
			}
		}
		if retryPattern < 0 || retryValue == len(value) {
			return false
		}
		retryValue += len(codePoint(value[retryValue:]))
		i, p = retryValue, retryPattern
	}
	return true
}
