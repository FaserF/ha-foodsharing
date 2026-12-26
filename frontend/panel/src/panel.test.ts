import { describe, expect, it } from "vitest";
import { resolveInitialPanelRoute } from "@faserf/ha-ui";
import { getDomainEntities } from "./views/custom-view";

describe("ha-foodsharing", () => {
  it("resolves initial panel route", () => {
    expect(resolveInitialPanelRoute({ startTab: "overview" }, "")).toEqual({
      tab: "overview",
      sysTab: "config",
    });
  });

  it("filters integration entities without matching unrelated automations/scripts", () => {
    const mockHass = {
      states: {
        "sensor.foodsharing_baskets": { entity_id: "sensor.foodsharing_baskets", state: "3" },
        "binary_sensor.foodsharing_sleeping_hat": {
          entity_id: "binary_sensor.foodsharing_sleeping_hat",
          state: "off",
        },
        "automation.foodsharing_notify": {
          entity_id: "automation.foodsharing_notify",
          state: "on",
        },
        "script.foodsharing_alert": {
          entity_id: "script.foodsharing_alert",
          state: "off",
        },
      },
    };
    const matched = getDomainEntities(mockHass as never, "foodsharing");
    expect(matched.map((e) => e.entity_id)).toEqual([
      "binary_sensor.foodsharing_sleeping_hat",
      "sensor.foodsharing_baskets",
    ]);
  });
});
