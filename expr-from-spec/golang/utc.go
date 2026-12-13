package expr

import (
	"errors"
	"time"
)

const utcLayout = "2006-01-02 15:04:05"

func parseUTC(text string) (time.Time, bool) {
	if len(text) != len(utcLayout) {
		return time.Time{}, false
	}
	for i := 0; i < len(utcLayout); i++ {
		if digit(utcLayout[i]) {
			if !digit(text[i]) {
				return time.Time{}, false
			}
		} else if text[i] != utcLayout[i] {
			return time.Time{}, false
		}
	}
	timestamp, err := time.Parse(utcLayout, text)
	return timestamp, err == nil
}

var utcFields = map[string]func(time.Time) int{
	"year": time.Time.Year, "month": func(t time.Time) int { return int(t.Month()) },
	"day": time.Time.Day, "day_of_month": time.Time.Day,
	"hour": time.Time.Hour, "hours": time.Time.Hour,
	"minute": time.Time.Minute, "minutes": time.Time.Minute,
	"second": time.Time.Second, "seconds": time.Time.Second,
}

func readUTC(context *EvaluationContext, text string) time.Time {
	if cached, ok := context.utcParsed[text]; ok {
		return cached
	}
	value, valid := parseUTC(text)
	if !valid {
		context.fail("invalid UTC timestamp: " + text)
		return time.Time{}
	}
	if context.utcParsed == nil {
		context.utcParsed = make(map[string]time.Time)
	}
	context.utcParsed[text] = value
	return value
}

func formatUTC(context *EvaluationContext, epoch int64) string {
	if cached, ok := context.utcFormatted[epoch]; ok {
		return cached
	}
	if epoch < minUTCEpoch || epoch > maxUTCEpoch {
		context.fail("UTC epoch out of range")
		return ""
	}
	text := time.Unix(epoch, 0).UTC().Format(utcLayout)
	if context.utcFormatted == nil {
		context.utcFormatted = make(map[int64]string)
	}
	context.utcFormatted[epoch] = text
	return text
}

func (c *compiler) lowerUTCField(name string, node expression, field func(time.Time) int) (lowered, error) {
	arg, err := c.lowerText(node)
	if err != nil {
		return lowered{}, err
	}
	switch name {
	case "day_of_month":
		name = "day"
	case "hours", "minutes", "seconds":
		name = name[:len(name)-1]
	}
	return c.identify(lowered{integer: unaryOperation(c, name, arg.text, func(context *EvaluationContext, text string) int64 {
		return int64(field(readUTC(context, text)))
	})}, name, "", arg), nil
}

func timestampParameter(candidate, peer expression, op tokenKind) bool {
	if _, ok := candidate.(parameter); !ok {
		return false
	}
	switch peer.(type) {
	case integerLiteral, stringLiteral:
		return true
	case parameter:
		return op == tokenMinus
	default:
		return false
	}
}

func utcDifference(context *EvaluationContext, left, right string) int64 {
	a := readUTC(context, left)
	if context.diagnostic != "" {
		return 0
	}
	b := readUTC(context, right)
	return a.Unix() - b.Unix()
}

const minUTCEpoch = -62167219200 // 0000-01-01 00:00:00 UTC
const maxUTCEpoch = 253402300799 // 9999-12-31 23:59:59 UTC

func (c *EvaluationContext) nowText() string {
	if c.now == "" {
		clock := c.clock
		if clock == nil {
			clock = time.Now
		}
		epoch := clock().Unix()
		if epoch < minUTCEpoch || epoch > maxUTCEpoch {
			c.fail("UTC clock out of range")
			return ""
		}
		c.now = formatUTC(c, epoch)
	}
	return c.now
}

func utcShift(context *EvaluationContext, text string, offset int64, subtract bool) string {
	base := readUTC(context, text).Unix()
	if context.diagnostic != "" {
		return ""
	}
	if subtract {
		if offset < base-maxUTCEpoch || offset > base-minUTCEpoch {
			context.fail("UTC shift out of range")
			return ""
		}
		return formatUTC(context, base-offset)
	}
	if offset < minUTCEpoch-base || offset > maxUTCEpoch-base {
		context.fail("UTC shift out of range")
		return ""
	}
	return formatUTC(context, base+offset)
}

func (c *compiler) lowerUTCArithmetic(op tokenKind, left, right lowered) (lowered, error) {
	name := operatorText(op)
	switch {
	case left.text != nil && right.text != nil && op == tokenMinus:
		return lowered{integer: binaryOperation(c, name, left.text, right.text, utcDifference)}, nil
	case left.text != nil && right.integer != nil:
		return lowered{text: binaryOperation(c, name, left.text, right.integer, func(context *EvaluationContext, text string, delta int64) string {
			return utcShift(context, text, delta, op == tokenMinus)
		})}, nil
	case left.integer != nil && right.text != nil && op == tokenPlus:
		return lowered{text: binaryOperation(c, name, left.integer, right.text, func(context *EvaluationContext, delta int64, text string) string {
			return utcShift(context, text, delta, false)
		})}, nil
	default:
		return lowered{}, errors.New("incompatible operands for UTC arithmetic")
	}
}
