import { describe, expect, it, vi } from "vitest";

import { successiveStates } from "@/lib/successive-states";

describe("successive states", () => {
  it("starts from the initial state and derives each state from the one before", async () => {
    const advance = vi.fn(
      async (current: number) => await Promise.resolve(current + 1),
    );
    const seen: number[] = [];
    for await (const state of successiveStates(1, advance)) {
      seen.push(state);
      if (state === 3) break;
    }
    expect(seen).toEqual([1, 2, 3]);
    expect(advance.mock.calls).toEqual([[1], [2]]);
  });
});
