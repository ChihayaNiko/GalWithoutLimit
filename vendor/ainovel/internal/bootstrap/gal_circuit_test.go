package bootstrap

import (
	"errors"
	"testing"
	"time"
)

type transientGalError struct{}

func (transientGalError) Error() string   { return "transient model failure" }
func (transientGalError) Retryable() bool { return true }

func TestGalCircuitTripsAndRecovers(t *testing.T) {
	now := time.Now()
	c := providerCircuit{now: func() time.Time { return now }}
	for i := 0; i < galFailureLimit; i++ {
		token, err := c.begin()
		if err != nil {
			t.Fatal(err)
		}
		c.finish(token, transientGalError{})
	}
	if _, err := c.begin(); !errors.Is(err, errGalProviderCircuit) {
		t.Fatalf("open circuit returned %v", err)
	}
	now = now.Add(galCooldown)
	probe, err := c.begin()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := c.begin(); !errors.Is(err, errGalProviderCircuit) {
		t.Fatalf("concurrent probe returned %v", err)
	}
	c.finish(probe, nil)
	if _, err := c.begin(); err != nil {
		t.Fatalf("circuit did not close: %v", err)
	}
}
