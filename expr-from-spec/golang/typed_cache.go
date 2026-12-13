package expr

import "slices"

type typedSlot[T any] struct {
	value T
	valid bool
}

type typedReadCounts struct{ hits, misses, lookups uint64 }

func resetSlots[T any](slots []typedSlot[T], size int) []typedSlot[T] {
	clear(slots)
	return slices.Grow(slots[:0], size)[:size]
}

func (c *EvaluationContext) integerSlot(slot int) *typedSlot[int64]  { return &c.integers[slot] }
func (c *EvaluationContext) doubleSlot(slot int) *typedSlot[float64] { return &c.doubles[slot] }
func (c *EvaluationContext) stringSlot(slot int) *typedSlot[string]  { return &c.strings[slot] }

func typedReader[T any](c *compiler, slot int, read func(*EvaluationContext) T, entry func(*EvaluationContext, int) *typedSlot[T]) func(*EvaluationContext) T {
	if c.options.Trace && !c.bypassTyped {
		prefix := "Interning." + [...]string{"integer:", "double:", "string:"}[typedKind[T]()]
		count := c.countTypedReads
		return func(context *EvaluationContext) T {
			item := entry(context, slot)
			if item.valid {
				context.traceEvent(prefix + "hit")
				if count {
					context.typedCounts.hits++
				}
				return item.value
			}
			context.traceEvent(prefix + "miss")
			if count {
				context.typedCounts.misses++
				context.typedCounts.lookups++
			}
			return fillSlot(context, item, read)
		}
	}
	if c.bypassTyped {
		if !c.countTypedReads {
			return read
		}
		return func(context *EvaluationContext) T {
			context.typedCounts.lookups++
			return read(context)
		}
	}
	if c.countTypedReads {
		return func(context *EvaluationContext) T {
			item := entry(context, slot)
			if item.valid {
				context.typedCounts.hits++
				return item.value
			}
			context.typedCounts.misses++
			context.typedCounts.lookups++
			return fillSlot(context, item, read)
		}
	}
	return func(context *EvaluationContext) T {
		item := entry(context, slot)
		if item.valid {
			return item.value
		}
		return fillSlot(context, item, read)
	}
}

func typedKind[T any]() readKind {
	var zero T
	switch any(zero).(type) {
	case int64:
		return integerKind
	case float64:
		return doubleKind
	default:
		return stringKind
	}
}

func fillSlot[T any](context *EvaluationContext, item *typedSlot[T], read func(*EvaluationContext) T) T {
	value := read(context)
	if context.diagnostic == "" {
		*item = typedSlot[T]{value: value, valid: true}
	}
	return value
}
