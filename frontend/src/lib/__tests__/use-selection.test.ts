// Tests for the multi-select hook: select all, shift ranges, items that disappear, and Escape.

import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useSelection } from "@/lib/use-selection";

// Renders the hook with a list; `rerender({ list })` changes the list later.
const setup = (ids = ["a", "b", "c", "d"]) => renderHook(({ list }) => useSelection(list), { initialProps: { list: ids } });

describe("useSelection", () => {
  it("selects everything, then clears", () => {
    const { result } = setup();
    act(() => result.current.toggle("b"));
    expect(result.current.some).toBe(true);
    act(() => result.current.toggleAll());
    expect(result.current.all).toBe(true);
    expect(result.current.count).toBe(4);
    act(() => result.current.toggleAll());
    expect(result.current.count).toBe(0);
  });

  it("selects a range in either direction with shift", () => {
    const { result } = setup();
    act(() => result.current.toggle("d"));
    act(() => result.current.toggle("b", true));
    expect([...result.current.ids].sort()).toEqual(["b", "c", "d"]);
  });

  it("drops items that leave the list", () => {
    const { result, rerender } = setup();
    act(() => result.current.toggleAll());
    rerender({ list: ["a", "c"] });
    expect([...result.current.ids].sort()).toEqual(["a", "c"]);
    expect(result.current.all).toBe(true);
  });

  it("clears on Escape unless something else handled the key", () => {
    const { result } = setup();
    act(() => result.current.toggle("a"));
    // An open dialog that used Escape itself marks the event as prevented.
    const handled = new KeyboardEvent("keydown", { key: "Escape", cancelable: true });
    handled.preventDefault();
    act(() => void window.dispatchEvent(handled));
    expect(result.current.count).toBe(1);
    act(() => void window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })));
    expect(result.current.count).toBe(0);
  });
});
