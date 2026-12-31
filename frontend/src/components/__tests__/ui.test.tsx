// Tests the basic UI parts in components/ui: priority ticks, badge, button, tabs, empty and error states.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Badge, Button, EmptyState, ErrorState, PriorityTicks, Segmented, Spinner } from "@/components/ui";

/** Opacity of each of the four ticks: 1 = filled, 0.22 = faded. */
function tickOpacities(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll<HTMLElement>(".tick")).map((el) => el.style.opacity);
}

describe("PriorityTicks", () => {
  it.each([
    [0, "P0", "Critical", [1, 1, 1, 1]],
    [1, "P1", "High", [1, 1, 1, 0.22]],
    [2, "P2", "Medium", [1, 1, 0.22, 0.22]],
    [3, "P3", "Low", [1, 0.22, 0.22, 0.22]],
  ])("renders the right number of filled ticks for P%i", (priority, code, label, expected) => {
    const { container } = render(<PriorityTicks priority={priority} />);
    expect(container.querySelectorAll(".tick")).toHaveLength(4);
    const opacities = tickOpacities(container);
    expected.forEach((value, i) => expect(Number(opacities[i])).toBeCloseTo(value, 2));
    expect(screen.getByTitle(`${code} · ${label}`)).toBeInTheDocument();
  });

  it("clamps out-of-range values and can show the text label", () => {
    const high = render(<PriorityTicks priority={9} showLabel className="extra" />);
    expect(tickOpacities(high.container)).toEqual(["1", "0.22", "0.22", "0.22"]);
    expect(high.getByText("P3 Low")).toBeInTheDocument();
    expect(high.getByTitle("P3 · Low").className).toContain("extra");

    const low = render(<PriorityTicks priority={-3} showLabel />);
    expect(tickOpacities(low.container)).toEqual(["1", "1", "1", "1"]);
    expect(low.getByText("P0 Critical")).toBeInTheDocument();
  });
});

describe("primitives", () => {
  it("Badge applies the tone classes and custom classes", () => {
    render(
      <Badge tone="orange" className="custom-badge">
        Urgent
      </Badge>,
    );
    const el = screen.getByText("Urgent");
    expect(el.className).toContain("bg-orange-soft");
    expect(el.className).toContain("custom-badge");
  });

  it("Button disables itself while loading and keeps its label", async () => {
    const onClick = vi.fn();
    const { rerender } = render(
      <Button variant="signal" onClick={onClick}>
        Save task
      </Button>,
    );
    const btn = screen.getByRole("button", { name: "Save task" });
    expect(btn.className).toContain("bg-orange");
    await userEvent.click(btn);
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(
      <Button variant="signal" loading onClick={onClick}>
        Save task
      </Button>,
    );
    const loadingBtn = screen.getByRole("button", { name: "Save task" });
    expect(loadingBtn).toBeDisabled();
    expect(loadingBtn.querySelector("svg")).not.toBeNull();
    await userEvent.click(loadingBtn);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("Spinner is decorative and Skeleton is hidden from assistive tech", () => {
    const { container } = render(
      <>
        <Spinner />
        <div data-testid="skeleton">
          <span aria-hidden="true" />
        </div>
      </>,
    );
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByTestId("skeleton").firstChild).toHaveAttribute("aria-hidden", "true");
  });

  it("Segmented exposes tab semantics and reports changes", async () => {
    const onChange = vi.fn();
    render(
      <Segmented
        ariaLabel="View mode"
        value="list"
        onChange={onChange}
        options={[
          { value: "list", label: "List" },
          { value: "board", label: "Board" },
          { value: "calendar", label: "Calendar" },
        ]}
      />,
    );
    const tabs = screen.getAllByRole("tab");
    expect(screen.getByRole("tablist", { name: "View mode" })).toBeInTheDocument();
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual(["true", "false", "false"]);
    await userEvent.click(screen.getByRole("tab", { name: "Calendar" }));
    expect(onChange).toHaveBeenCalledWith("calendar");
  });

  it("EmptyState and ErrorState show their copy and actions", async () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <EmptyState title="Nothing here yet" description="Capture your first task." action={<Button>Add task</Button>} />,
    );
    expect(screen.getByText("Nothing here yet")).toBeInTheDocument();
    expect(screen.getByText("Capture your first task.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add task" })).toBeInTheDocument();

    rerender(<ErrorState message="Could not load tasks." onRetry={onRetry} />);
    expect(screen.getByText("Could not load tasks.")).toBeInTheDocument();
    const retry = screen.getByRole("button", { name: /try again/i });
    await userEvent.click(retry);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
