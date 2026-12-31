import { beforeEach, expect, it } from "vitest";
import { useUI } from "@/stores/ui";

beforeEach(() => {
  window.localStorage.clear();
  useUI.setState({ navFolded: false, closedGroups: [] });
});

it("remembers the folded menu and closed groups", () => {
  useUI.getState().setNavFolded(true);
  useUI.getState().toggleGroup("jobs");
  useUI.setState({ navFolded: false, closedGroups: [] });
  useUI.getState().loadNav();
  expect(useUI.getState()).toMatchObject({ navFolded: true, closedGroups: ["jobs"] });
  useUI.getState().toggleGroup("jobs");
  expect(useUI.getState().closedGroups).toEqual([]);
});

it("ignores damaged saved data", () => {
  window.localStorage.setItem("taskpilot.nav", "{oops");
  useUI.getState().loadNav();
  expect(useUI.getState()).toMatchObject({ navFolded: false, closedGroups: [] });
});
