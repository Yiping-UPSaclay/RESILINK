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

test("AC5: choosing in a list leaves its other choices there, and several can be chosen", async ({ page }) => {
  await open(page);
  const system = page.locator(".filter", { has: page.getByRole("button", { name: /^System/ }) });
  const choice = (name: string) => system.locator(".bp6-control", { hasText: name });
  const total = async () => Number((await page.locator(".panel-head .quiet").first().innerText()).replace(/\D/g, ""));
  const [power, gas] = [await choice("Electricity").locator(".count").innerText(), await choice("Gas").locator(".count").innerText()].map(Number);
  await choice("Electricity").click();
  await expect.poll(total).toBe(power);
  await expect(choice("Gas").locator(".count")).toHaveText(String(gas)); // what it would add
  await expect(choice("Mobile telecom")).toBeVisible();
  await choice("Gas").click();
  await expect.poll(total).toBe(power! + gas!);
});

test("AC5: hazards are on the map, and lead to who loses service", async ({ page }) => {
  await open(page, "#release=synthetic-2026.11.0&type=hazard_scenario&q=rp1000");
  await expect(page.locator(".row")).toHaveCount(1);
  await expect(page.locator(".hint")).toHaveCount(0); // not 'no position'
  await page.waitForTimeout(1200); // the map moves to it
  const [x, y] = await pointAt(page, 0, 0);
  await expect(page.locator(".hover-card")).toContainText("River flood, 1,000 years");
  await page.mouse.click(x, y);
  await expect(title(page)).toHaveText("River flood, 1,000 years");
  await page.getByRole("button", { name: "Show results" }).click(); // no run was chosen before
  await expect(page.locator(".results-legend")).toBeVisible();
  await expect(page.getByRole("button", { name: "Scenario: River flood, 1,000 years" })).toBeVisible();
});

for (const [family, kinds] of Object.entries({
  "infrastructure and data": ["Lines", "Hazards", "Releases", "Sources"],
  "studies and knowledge": ["Studies", "Methods", "Papers", "Rules", "Link sources"],
  "knowledge, continued": ["Assumptions", "Evidence", "Documents"],
}))
  test(`every kind of object the lab knows can be listed and opened: ${family}`, async ({ page }) => {
    await open(page);
    for (const kind of kinds) {
      await page.locator(".rail").getByText(kind, { exact: true }).click();
      await expect(page.locator(".explorer h2")).toHaveText(kind);
      const first = page.locator(".row").first();
      await first.click();
      await expect(title(page)).toHaveText(await first.locator(".row-title").innerText());
    }
  });

test("a rule says who relies on whom", async ({ page }) => {
  await open(page);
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
  await page.evaluate(() => (location.hash = "#release=synthetic-2026.11.0&type=benchmark_score"));
  await expect(page.locator(".explorer")).toContainText("clearance");
  problems = problems.filter((p) => !p.includes("403")); // the refusal itself
});

test("ADR-0012: the links come from the chosen source, in every panel", async ({ page }) => {
  await open(page, "#release=synthetic-2026.11.0&type=asset&open=asset:gas.compressor:syn:C1");
  const reliesOn = page.locator(".object-body .bp6-section", { hasText: "Relies on" }).first();
  await expect(reliesOn.locator(".bp6-tag").first()).toHaveText("2"); // its compressors, and its auxiliaries
  await expect(page.locator(".flow-legend")).toContainText("From: Approved links and rules");

  await page.getByRole("button", { name: /Links from/ }).click();
  await page.locator(".links-menu").getByText("Synthetic territory rules", { exact: true }).click(); // knows no auxiliaries
  await expect(reliesOn.locator(".bp6-tag").first()).toHaveText("1");
  await expect(page.locator(".flow-legend")).toContainText("From: Synthetic territory rules");
  expect(page.url()).toContain("links=synthetic_v1");
  await page.reload();
  await expect(reliesOn.locator(".bp6-tag").first()).toHaveText("1");
});

test("ADR-0012: a source says how it differs from the approved one, and can be put in use", async ({ page }) => {
  await open(page, "#release=synthetic-2026.11.0&type=asset&open=asset:gas.compressor:syn:C1");
  await expect(page.locator(".object-body")).toContainText("Relies on");
  await page.locator(".rail").getByText("Link sources", { exact: true }).hover();
  await expect(page.locator(".bp6-tooltip")).toBeVisible(); // it lies over the list, and must not stop a click there
  await page.locator(".rail").getByText("Link sources", { exact: true }).click();
  await page.locator(".row").getByText("No dependencies", { exact: true }).click();
  await expect(page.locator(".difference")).toContainText("Only among the approved");
  await page.getByRole("button", { name: "Use these links" }).click();
  await expect(page.getByRole("button", { name: "Links in use" })).toBeVisible();
  await page.getByRole("button", { name: "Previous object" }).click();
  await expect(title(page)).toContainText("ompressor");
  await expect(page.locator(".object-body")).not.toContainText("Relies on");
});

const showRun = async (page: Page, hash: string) => {
  await open(page, hash);
  await page.getByRole("button", { name: "Run: Show the results of a run" }).click();
  await page.getByRole("listbox", { name: "Runs" }).getByText("browser_tests").click();
  await expect(page.locator(".results-legend")).toBeVisible();
};
const pointAt = async (page: Page, dx: number, dy: number) => {
  const box = (await page.locator(".map-canvas").boundingBox())!;
  const [x, y] = [box.x + box.width / 2 + dx, box.y + box.height / 2 + dy];
  await page.mouse.move(x - 12, y);
  await page.mouse.move(x, y, { steps: 3 });
  return [x, y] as const;
};

test("ADR-0013: a run's results colour the map; a place says its figures, and opens as the same commune", async ({ page }) => {
  await showRun(page, "#release=synthetic-2026.11.0&type=commune");
  await expect(page.getByRole("button", { name: "Scenario: River flood, 1,000 years" })).toBeVisible(); // the costliest first
  await expect(page.locator(".results-legend")).toContainText("By 200 m square");
  await page.waitForTimeout(800); // drawn
  await pointAt(page, 40, 40);
  await expect(page.locator(".hover-card")).toContainText("200 m square, Commune");

  await expect(async () => { // a click during the map's movement counts for less than a step
    await page.locator(".maplibregl-ctrl-zoom-out").click({ delay: 50 });
    await expect(page.locator(".results-legend")).toContainText("By commune", { timeout: 700 });
  }).toPass();
  await page.waitForTimeout(1200);
  const [x, y] = await pointAt(page, 8, 8);
  const card = page.locator(".hover-card");
  const name = await card.locator("strong").innerText();
  expect(name).toMatch(/^Commune SYN/);
  const hours = await card.locator("dl > div", { hasText: "Hours without service" }).locator("dd").innerText();
  await page.mouse.click(x, y);
  await expect(title(page)).toHaveText(name);
  await expect(page.locator(".by-system tr", { hasText: "Electricity" }).locator("td").nth(1)).toHaveText(hours);
});

test("ADR-0013: the scenario, the system and the measure are choices, and the address keeps them", async ({ page }) => {
  await showRun(page, "#release=synthetic-2026.11.0&type=commune");
  await page.getByRole("button", { name: /^Scenario:/ }).click();
  await page.getByLabel("Find a scenario").fill("flood 100");
  await expect(page.getByRole("listbox", { name: "Scenarios" }).getByRole("option")).toHaveCount(1); // not the 1,000 years
  await page.getByRole("listbox", { name: "Scenarios" }).getByText("River flood, 100 years").click();
  await page.getByRole("radio", { name: /Mobile telecom/ }).click();
  await page.getByLabel("Measure").selectOption({ label: "Chance of disruption" });
  await expect(page.locator(".results-legend")).toContainText("Mobile telecom: chance of more than 4 h");
  await page.reload();
  await expect(page.getByRole("button", { name: "Scenario: River flood, 100 years" })).toBeVisible();
  await expect(page.locator(".results-legend")).toContainText("Mobile telecom: chance of more than 4 h");

  await page.getByRole("button", { name: /^Scenario:/ }).click();
  await page.getByRole("listbox", { name: "Scenarios" }).getByText("An average year").click();
  await expect(page.locator(".system.active")).toContainText("lost a year");
  await expect(page.locator(".results-legend")).toContainText("in an average year"); // no chance for a year: the hours
  await page.getByRole("button", { name: "Most affected" }).click();
  const worst = page.locator(".affected tbody tr").first();
  const name = await worst.locator("td").first().innerText();
  await worst.click();
  await expect(title(page)).toHaveText(name);
});

test("ADR-0013: a run opens like any object, shows its results, and they can be put away", async ({ page }) => {
  await open(page, "#release=synthetic-2026.11.0&type=run");
  await expect(page.locator(".results-legend")).toHaveCount(0);
  await page.locator(".row").first().click();
  await page.getByRole("button", { name: "Show results" }).click();
  await expect(page.locator(".results-legend")).toBeVisible();
  await page.locator(".rail").getByText("Hazards", { exact: true }).click();
  await page.locator(".row").getByText("River flood, 10 years", { exact: true }).click();
  await page.getByRole("button", { name: "Show results" }).click();
  await expect(page.getByRole("button", { name: "Scenario: River flood, 10 years" })).toBeVisible();
  await page.getByRole("button", { name: "Hide the results" }).click();
  await expect(page.locator(".results-legend")).toHaveCount(0);
  expect(page.url()).not.toContain("run=");
});

const openPage = async (page: Page, hash: string) => { // the map behind it need not be ready
  await page.goto(`/${hash}`);
  await expect(page.locator(".page h1")).toBeVisible();
};
const STUDY = "#release=synthetic-2026.11.0&type=study&open=study:browser_study";
const answer = (page: Page, name: string) => page.locator(".answers tbody tr", { hasText: name });

test("ADR-0014: from a question to its study, two plans compared, the method behind one, and its paper", async ({ page }) => {
  await open(page);
  await page.locator(".rail").getByText("Studies", { exact: true }).click();
  await expect(page.locator(".page h1")).toHaveText("What do you want to know?");
  const asked = page.locator(".question", { hasText: "What should be protected, within a budget?" });
  await asked.getByRole("button", { name: /What should be protected here/ }).click();
  await expect(page.locator(".page h1")).toHaveText("What should be protected here?");
  await expect(title(page)).toHaveText("What should be protected here?"); // the panel beside follows

  await expect(page.locator(".answers tbody tr")).toHaveCount(3);
  await expect(answer(page, "Do nothing")).toContainText("–"); // compared with itself
  for (const plan of ["Most affected first", "By a colleague"]) await expect(answer(page, plan).locator(".change")).not.toHaveText("–");
  await expect(answer(page, "Most affected first")).toContainText("3 protected");
  await expect(answer(page, "By a colleague")).toContainText("1 protected, 1 given backup power");
  const [yearly] = await answer(page, "Do nothing").locator(".loss b").allInnerTexts();
  await page.getByLabel("Scenario").selectOption({ label: "River flood, 100 years" });
  await expect(answer(page, "Do nothing").locator(".loss b")).not.toHaveText(yearly!);
  await expect(page.locator(".answers thead")).toContainText("In a bad case");

  await answer(page, "By a colleague").click();
  await expect(page.locator(".content").first()).toContainText("Add backup power");
  await expect(title(page)).toHaveText("By a colleague");

  await answer(page, "Most affected first").click();
  await page.locator(".object-body").getByText("Most affected first", { exact: true }).last().click(); // its method
  await expect(page.locator(".page")).toContainText("How far it is validated");
  await expect(page.locator(".checks").first()).toContainText("Does what its equations say");

  await page.locator(".page header .link").first().click(); // the question it answers
  await page.locator(".method-line", { hasText: "Robust planning before a hazard" }).click(); // planned: from a paper
  await expect(page.locator(".checks").last()).toContainText("Missing in synthetic-2026.11.0");
  await page.locator(".page header").getByText("Fang and Zio, 2019").click();
  await expect(page.locator(".page h1")).toContainText("An adaptive robust framework");
  await expect(page.locator(".content")).toContainText("Robust planning within a budget");
  await page.reload();
  await expect(page.locator(".page h1")).toContainText("An adaptive robust framework"); // the address keeps it
});

test("ADR-0014: what a plan avoids is on the map, and leads back to its study", async ({ page }) => {
  await openPage(page, STUDY);
  await page.getByLabel("System", { exact: true }).selectOption({ label: "Gas" });
  await page.getByRole("button", { name: "Show Most affected first on the map" }).click();
  await expect(page.locator(".results-legend")).toContainText("People-hours avoided");
  await expect(page.locator(".results-legend")).toContainText("Gas:");
  await expect(page.locator(".system.active")).toContainText("avoided a year"); // the figures say the same as the map
  await page.getByRole("button", { name: "Most affected", exact: true }).click();
  await expect(page.locator(".affected thead")).toContainText("Hours of outage avoided");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "About these results" }).click();
  await page.getByRole("button", { name: "Open its study" }).click();
  await expect(page.locator(".page h1")).toHaveText("What should be protected here?");
  await expect(page.locator(".scenario-bar")).toHaveCount(0);
});

test("ADR-0014: what is read stays while details open beside it; a place takes back to the map", async ({ page }) => {
  await openPage(page, STUDY);
  await page.locator(".page").getByRole("button", { name: "A-PLAN-01" }).click();
  await expect(page.locator(".object-body")).toContainText("A-PLAN-01");
  await expect(page.locator(".page h1")).toHaveText("What should be protected here?");
  expect(page.url()).toContain("page=study");
  await answer(page, "By a colleague").click();
  await page.locator(".content").getByText("Mobile site S01").click();
  await expect(title(page)).toHaveText("Mobile site S01");
  await expect(page.locator('.stage-bar [aria-checked="true"]')).toHaveText("Map");
  await page.getByRole("button", { name: "Previous object" }).click();
  await expect(page.locator(".page h1")).toHaveText("What should be protected here?");
});

test("ADR-0014: a study not computed yet says how to compute it, and a file can answer it", async ({ page }) => {
  await openPage(page, "#release=synthetic-2026.11.0&type=study&open=study:synthetic_flood_protection");
  await expect(answer(page, "Most affected first")).toContainText("Not computed yet");
  await expect(page.locator(".command").first()).toContainText("resilink studies compute synthetic_flood_protection");
  await expect(page.locator(".command").nth(1)).toContainText("resilink studies export synthetic_flood_protection");
});
