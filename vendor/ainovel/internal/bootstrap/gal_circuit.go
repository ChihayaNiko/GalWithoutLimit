package bootstrap

import (
	"context"
	"errors"
	"sync"
	"time"

	"github.com/voocel/agentcore"
	"github.com/voocel/agentcore/llm"
)

var errGalProviderCircuit = errors.New("GalWithoutLimit: model provider circuit open")

const galFailureLimit = 3
const galCooldown = 30 * time.Second

type providerCircuit struct {
	mu       sync.Mutex
	failures int
	until    time.Time
	probing  bool
	epoch    uint64
	now      func() time.Time
}

func (c *providerCircuit) begin() (uint64, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.until.IsZero() {
		if c.now().Before(c.until) || c.probing {
			return 0, errGalProviderCircuit
		}
		c.probing = true
	}
	return c.epoch, nil
}

func (c *providerCircuit) finish(epoch uint64, err error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if epoch != c.epoch {
		return
	}
	probe := c.probing
	c.probing = false
	if err == nil {
		c.failures = 0
		c.until = time.Time{}
		return
	}

	var retryable agentcore.RetryableError
	transient := errors.Is(err, agentcore.ErrStreamPartial) ||
		(errors.As(err, &retryable) && retryable.Retryable())
	if !transient {
		return
	}
	c.failures++
	if probe || c.failures >= galFailureLimit {
		c.until = c.now().Add(galCooldown)
		c.epoch++
	}
}

type galCircuitModel struct {
	*llm.LiteLLMAdapter
	circuit providerCircuit
}

func (m *galCircuitModel) Generate(ctx context.Context, messages []agentcore.Message, tools []agentcore.ToolSpec, opts ...agentcore.CallOption) (*agentcore.LLMResponse, error) {
	epoch, err := m.circuit.begin()
	if err != nil {
		return nil, err
	}
	result, err := m.LiteLLMAdapter.Generate(ctx, messages, tools, opts...)
	if ctx.Err() != nil {
		m.circuit.finish(epoch, ctx.Err())
	} else {
		m.circuit.finish(epoch, err)
	}
	return result, err
}

func (m *galCircuitModel) GenerateStream(ctx context.Context, messages []agentcore.Message, tools []agentcore.ToolSpec, opts ...agentcore.CallOption) (<-chan agentcore.StreamEvent, error) {
	epoch, err := m.circuit.begin()
	if err != nil {
		return nil, err
	}
	source, err := m.LiteLLMAdapter.GenerateStream(ctx, messages, tools, opts...)
	if err != nil {
		if ctx.Err() != nil {
			m.circuit.finish(epoch, ctx.Err())
		} else {
			m.circuit.finish(epoch, err)
		}
		return nil, err
	}
	out := make(chan agentcore.StreamEvent)
	go func() {
		defer close(out)
		finished := false
		forward := true
		for event := range source {
			if !finished {
				switch event.Type {
				case agentcore.StreamEventDone:
					m.circuit.finish(epoch, nil)
					finished = true
				case agentcore.StreamEventError:
					outcome := event.Err
					if ctx.Err() != nil {
						outcome = ctx.Err()
					}
					m.circuit.finish(epoch, outcome)
					finished = true
				}
			}
			if forward {
				select {
				case out <- event:
				case <-ctx.Done():
					forward = false
				}
			}
		}
		if !finished {
			outcome := ctx.Err()
			if outcome == nil {
				outcome = agentcore.ErrStreamPartial
			}
			m.circuit.finish(epoch, outcome)
		}
	}()
	return out, nil
}
