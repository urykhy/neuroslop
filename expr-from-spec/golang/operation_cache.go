package expr

import "slices"

type operationValue uint8

const (
	operationMiss operationValue = iota
	operationFalse
	operationTrue
)

// OperationCacheCounts counts reached comparison and LIKE probes in a batch.
type OperationCacheCounts struct{ Hits, Misses uint64 }

type operationCache struct {
	values []operationValue
	counts OperationCacheCounts
}

func (c *operationCache) reset(size int) {
	clear(c.values)
	c.values = slices.Grow(c.values[:0], size)[:size]
	c.counts = OperationCacheCounts{}
}

func (c *operationCache) probe(slot int) operationValue {
	value := c.values[slot]
	if value == operationMiss {
		c.counts.Misses++
	} else {
		c.counts.Hits++
	}
	return value
}

func (c *EvaluationContext) storeOperation(slot int, value int64) {
	if c.diagnostic == "" {
		c.operations.values[slot] = operationFalse + operationValue(condition(value != 0))
	}
}

// OperationCacheCounts returns the number of hits and misses in the last batch.
func (c *EvaluationContext) OperationCacheCounts() OperationCacheCounts { return c.operations.counts }

type structuralKey struct {
	op, literal string
	children    [3]int
	kind        readKind
}

func (c *compiler) identify(value lowered, op, literal string, children ...lowered) lowered {
	key := structuralKey{op: op, literal: literal}
	switch {
	case value.text != nil:
		key.kind = stringKind
		value.textDerived = true
	case value.double != nil:
		key.kind = doubleKind
	}
	for i, child := range children {
		key.children[i] = child.identity
		value.textDerived = value.textDerived || child.textDerived
	}
	if c.nodes == nil {
		c.nodes = make(map[structuralKey]int)
	}
	id, ok := c.nodes[key]
	if !ok {
		id = len(c.nodes) + 1 // Zero marks a missing child.
		c.nodes[key] = id
	}
	value.identity = id
	return value
}

func (c *compiler) cachePredicate(identity int, name string, evaluate intEntry) intEntry {
	if c.bypassOperation {
		return evaluate
	}
	if c.opSlots == nil {
		c.opSlots = make(map[int]int)
	}
	slot, ok := c.opSlots[identity]
	if !ok {
		slot = len(c.opSlots)
		c.opSlots[identity] = slot
	}
	if c.options.Trace {
		return func(context *EvaluationContext) int64 {
			start := len(context.traceEvents)
			if cached := context.operations.probe(slot); cached != operationMiss {
				value := int64(cached - operationFalse)
				context.traceEvent("OpCache:hit")
				context.traceOperation(name, "<skipped>", value, start)
				return value
			}
			context.traceEvent("OpCache:miss")
			context.traceStart = start + 1
			value := evaluate(context)
			context.traceStart = 0
			context.storeOperation(slot, value)
			return value
		}
	}
	return func(context *EvaluationContext) int64 {
		if cached := context.operations.probe(slot); cached != operationMiss {
			return int64(cached - operationFalse)
		}
		value := evaluate(context)
		context.storeOperation(slot, value)
		return value
	}
}
