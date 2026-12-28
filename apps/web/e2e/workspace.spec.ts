import { expect, test, type Page } from "@playwright/test";

const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");
let problems: string[] = [];

test.beforeEach(async ({ page }) => {
  problems = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
  await page.route("https://data.geopf.fr/**", (r) => r.fulfill({ contentType: "image/png", body: PNG })); // no internet
});
test.afterEach(() => expect(problems).toEqual([]));

const title = (page: Page) => page.locator(".object h1");
const open = async (page: Page, hash = "") => {
  await page.goto(`/${hash}`);
  await expect(page.locator(".row").first()).toBeVisible();
  await expect(page.locator('.map-view[data-ready="yes"]')).toBeAttached();
};

test("AC2: one selection, followed by every panel", async ({ page }) => {
  await open(page);
  await page.keyboard.press("/");
  await page.keyboard.type("s00 mobile"); // words in any order
  await expect(page.locator(".hit").first()).toContainText("Mobile site S00");
  await page.keyboard.press("Enter");
  await expect(title(page)).toHaveText("Mobile site S00");

  await expect(page.locator(".flow-legend")).toContainText("Electricity supports mobile telecom"); // drawn on the map

  await page.getByRole("button", { name: "Connections" }).click();
  await expect.poll(async () => Number(await page.locator(".graph-canvas").getAttribute("data-nodes"))).toBeGreaterThan(3);

  const support = page.locator(".linked", { has: page.locator(".chance") }).first();
  const name = await support.locator(".row-title").innerText();
  await support.click(); // what the site relies on
  await expect(title(page)).toHaveText(name);
  await page.getByRole("button", { name: "Previous object" }).click();
  await expect(title(page)).toHaveText("Mobile site S00");

  await page.locator(".stage-bar").getByText("Table").click();
  await page.getByLabel("Filter by words").fill("s00");
  await expect(page.locator(".objects-table tr.selected")).toContainText("Mobile site S00");
  await expect(page.locator(".row.selected")).toContainText("Mobile site S00");
});

test("AC3: a point on the map shows its details, then opens", async ({ page }) => {
  await open(page, `#release=synthetic-2026.11.0&type=asset&q=lng`);
  await expect(page.locator(".row")).toHaveCount(1);
  await page.waitForTimeout(1200); // the map moves to the one object found
  const box = (await page.locator(".map-canvas").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2 - 30, box.y + box.height / 2);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 4 });
  await expect(page.locator(".hover-card")).toContainText("LNG terminal");
  await expect(page.locator(".hover-card")).toContainText("System"); // looked up while the pointer rests
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(title(page)).toContainText("LNG terminal");
});

test("filters narrow the set, and the address brings it back", async ({ page }) => {
  await open(page);
  await page.locator(".filters").getByText("Mobile site", { exact: true }).click();
  await expect(page.locator(".panel-head").first()).toContainText("16");
  await page.locator(".row").first().click();
  const chosen = await title(page).innerText();
  expect(page.url()).toContain("f.class=mobile_site");
  await page.reload();
  await expect(page.locator(".panel-head").first()).toContainText("16");
  await expect(title(page)).toHaveText(chosen);
  await page.getByRole("button", { name: "Clear" }).click();
  await expect(page.locator(".panel-head").first()).not.toContainText("16");
});

test("every kind of object the lab knows can be listed and opened", async ({ page }) => {
  await open(page);
  for (const kind of ["Lines", "Hazards", "Releases", "Sources", "Rules", "Assumptions", "Evidence", "Documents"]) {
    await page.locator(".rail").getByText(kind, { exact: true }).click();
    await expect(page.locator(".explorer h2")).toHaveText(kind);
    const first = page.locator(".row").first();
    await first.click();
    await expect(title(page)).toHaveText(await first.locator(".row-title").innerText());
  }
  await page.locator(".rail").getByText("Rules", { exact: true }).click();
  await page.locator(".row").first().click();
  await expect(title(page)).toContainText("relies on");
});

test("a lower clearance hides what others may not see", async ({ page }) => {
  await open(page);
  await page.getByLabel("Clearance").selectOption("public");
  await page.route("**/api/v1/ops/objects.search", async (r) => {
    expect(r.request().headers()["x-resilink-clearance"]).toBe("public");
    await r.continue();
  });
  await page.locator(".rail").getByText("Scores", { exact: true }).click();
  await expect(page.locator(".explorer")).toContainText("clearance");
  problems = problems.filter((p) => !p.includes("403")); // the refusal itself
});
