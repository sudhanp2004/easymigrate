import { describe, expect, it } from "vitest";
import { pageName } from "./PageViews";

describe("pageName", () => {
  it("names the public pages and the steps of the app", () => {
    expect(pageName("/")).toBe("home");
    expect(pageName("/guide")).toBe("guide");
    expect(pageName("/app/scan")).toBe("scan");
  });
  it("sends nothing for anything else", () => {
    expect(pageName("/admin")).toBeNull();
    expect(pageName("/app")).toBeNull();
    expect(pageName("/app/secret-thing")).toBeNull();
  });
});
