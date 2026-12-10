import type { ActionItem, ItemUpdate } from "@r2/contracts";
import { describe, expect, test } from "vitest";
import { link, merge, settle, unionGroups } from "./extract.ts";

function item(overrides: Partial<ActionItem> = {}): ActionItem {
  return {
    action: "Send Dana the cost estimate",
    kind: "request",
    accountable: "Chad",
    accountableInferred: true,
    selfAssigned: false,
    due: "Friday",
    saidAtSeconds: 100,
    quote: "Chad, can you get Dana the estimate?",
    updates: [],
    ...overrides,
  };
}

function update(overrides: Partial<ItemUpdate> = {}): ItemUpdate {
  return {
    change: "detail",
    note: "n",
    accountable: null,
    due: null,
    saidAtSeconds: 500,
    quote: "q",
    ...overrides,
  };
}

describe("settle", () => {
  test("Given updates out of order, When settled, Then the latest owner and timing win, the status is untouched, in the order said", () => {
    const settled = settle(
      item({
        updates: [
          update({ change: "done", saidAtSeconds: 9000 }),
          update({ change: "reassigned", accountable: "Dana", saidAtSeconds: 300 }),
          update({ change: "moved", due: "Monday", saidAtSeconds: 200 }),
          update({ change: "moved", due: "Thursday", saidAtSeconds: 400 }),
        ],
      }),
    );
    expect(settled).toMatchObject({
      accountable: "Dana",
      accountableInferred: false,
      due: "Thursday",
    });
    expect(settled).not.toHaveProperty("status");
    expect(settled.updates.map((u) => u.saidAtSeconds)).toEqual([200, 300, 400, 9000]);
  });

  test("Given a call-off with no other change, When settled, Then the item is kept unchanged, the call-off only a line under it", () => {
    const settled = settle(item({ updates: [update({ change: "called-off" })] }));
    expect(settled).toMatchObject({
      action: "Send Dana the cost estimate",
      accountable: "Chad",
      due: "Friday",
      updates: [{ change: "called-off" }],
    });
    expect(settled).not.toHaveProperty("status");
  });
});

describe("link, then merge", () => {
  test("Given updates linked to two items the model then merges, When folded, Then the merged item carries both", () => {
    const items = [
      item({ saidAtSeconds: 100 }),
      item({ saidAtSeconds: 2000 }),
      item({ action: "Other", saidAtSeconds: 50 }),
    ];
    const updates = [
      update({ saidAtSeconds: 900 }),
      update({ saidAtSeconds: 3000 }),
      update({ saidAtSeconds: 10 }),
    ];

    const linked = link(items, updates, [
      [0, 0],
      [1, 1],
      [1, 2],
      [7, 0],
      [0, 99],
    ]);
    const merged = merge(linked.items, [[0, 1]]);

    expect(linked.unlinked.map((u) => u.saidAtSeconds)).toEqual([10]);
    expect(merged).toHaveLength(2);
    expect(merged[1]?.updates.map((u) => u.saidAtSeconds)).toEqual([900, 3000]);
    expect(merged[0]?.updates).toEqual([]); // update 1 went to its first link only
  });
});

test("Given merge groups from overlapping windows, When unioned, Then groups sharing an item join and singletons drop", () => {
  expect(unionGroups([[1, 2], [2, 5], [7], [9, 8], []])).toEqual([
    [1, 2, 5],
    [8, 9],
  ]);
});
