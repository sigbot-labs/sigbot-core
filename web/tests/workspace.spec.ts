import { test, expect, type Page } from "@playwright/test";

async function authguardEnabled(page: Page): Promise<boolean> {
  await page.goto("/");
  return page.evaluate(async () => {
    const response = await fetch("/runtime-config.json");
    return response.headers.get("content-type")?.includes("application/json")
      ? Boolean((await response.json()).enabled)
      : false;
  });
}

// These checks use the actual web server. API responses are never intercepted.
test("workspace navigation and account panels remain accessible", async ({
  page,
}, testInfo) => {
  await page.goto("/");
  for (const label of [
    "Overview",
    "市场行情",
    "Workflow",
    "数据源",
    "交易所",
  ]) {
    await page.getByRole("link", { name: label, exact: true }).click();
    await expect(page.getByRole("main")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: label, exact: true }),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`${label}.png`),
      fullPage: true,
    });
  }
  await page.getByRole("button", { name: "通知", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "通知中心" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "个人菜单" }).click();
  await expect(page.getByRole("menu", { name: "账户菜单" })).toBeVisible();
});

test("workflow graph edits use real canvas nodes and edges", async ({
  page,
}, testInfo) => {
  await page.goto("/#workflows");
  await page.getByRole("button", { name: "新建 Workflow" }).click();
  await page
    .getByLabel("Workflow 名称", { exact: true })
    .fill("Playwright graph verification");
  await page
    .getByRole("button", { name: "添加 Datafeed", exact: true })
    .click();
  await page
    .getByRole("button", { name: "添加 Evaluator", exact: true })
    .click();
  await page
    .getByRole("button", { name: "添加 Strategy", exact: true })
    .click();
  await expect(page.locator(".react-flow__node")).toHaveCount(3);
  await expect
    .poll(async () => {
      const canvas = await page.getByTestId("workflow-canvas").boundingBox();
      const positions = await page
        .locator(".react-flow__node")
        .evaluateAll((elements) =>
          elements.map((element) => {
            const box = element.getBoundingClientRect();
            return {
              left: box.left,
              right: box.right,
              top: box.top,
              bottom: box.bottom,
            };
          }),
        );
      return (
        canvas !== null &&
        positions.every(
          (box) =>
            box.left >= canvas.x &&
            box.right <= canvas.x + canvas.width &&
            box.top >= canvas.y &&
            box.bottom <= canvas.y + canvas.height,
        )
      );
    })
    .toBe(true);
  await page.getByLabel("起点节点", { exact: true }).selectOption("1");
  await page.getByLabel("终点节点", { exact: true }).selectOption("2");
  await page.getByRole("button", { name: "添加连线", exact: true }).click();
  await expect(page.getByTestId("workflow-edge-count")).toHaveText("1 条连线");
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await expect(
    page.getByRole("button", { name: "运行 Workflow", exact: true }),
  ).toBeDisabled();
  await page.screenshot({
    path: testInfo.outputPath("workflow-editor.png"),
    fullPage: true,
  });
});

test("personal settings gate Live mode and retain language, theme and environment", async ({
  page,
}, testInfo) => {
  await page.goto("/?env=research_42");
  await expect(page.getByLabel("当前部署环境")).toHaveValue("research_42");
  const badge = page.getByTestId("workspace-trading-mode");
  await expect(badge).toContainText("Paper");
  const paperColor = await page
    .locator(".topbar")
    .evaluate((element) => getComputedStyle(element).backgroundColor);
  await page.getByRole("button", { name: "个人菜单", exact: true }).click();
  const menu = page.getByRole("menu", { name: "账户菜单" });
  await expect(menu.getByRole("group").first()).toHaveAttribute(
    "data-testid",
    "profile-trading-mode",
  );
  await page.getByTestId("set-live-mode").click();
  await expect(page.getByRole("alertdialog")).toBeVisible();
  await expect(badge).toContainText("Paper");
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "取消", exact: true })
    .click();
  await expect(badge).toContainText("Paper");
  await page.getByTestId("set-live-mode").click();
  await page.getByTestId("confirm-live-mode").click();
  await expect(badge).toContainText("Live");
  await expect
    .poll(() =>
      page
        .locator(".topbar")
        .evaluate((element) => getComputedStyle(element).backgroundColor),
    )
    .not.toBe(paperColor);
  await page.getByTestId("locale-en_US").click();
  await expect(
    page.getByRole("link", { name: "Markets", exact: true }),
  ).toBeVisible();
  await page.getByTestId("theme-dark").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({
    path: testInfo.outputPath("live-dark-en.png"),
    fullPage: true,
  });
  await page.reload();
  await expect(badge).toContainText("Live");
  await expect(page.getByLabel("Current deployment environment")).toHaveValue(
    "research_42",
  );
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page
    .getByRole("button", { name: "Personal menu", exact: true })
    .click();
  await page.getByTestId("set-paper-mode").click();
  await page.getByTestId("theme-light").click();
  await page.getByTestId("locale-zh_CN").click();
  await page.keyboard.press("Escape");
  await expect(badge).toContainText("Paper");
  await page.getByRole("link", { name: "数据源", exact: true }).click();
  await page.getByRole("button", { name: "连接数据源", exact: true }).click();
  await expect(page.getByRole("dialog").getByLabel("部署环境")).toHaveValue(
    "RESEARCH_42",
  );
  await page.screenshot({
    path: testInfo.outputPath("paper-light-zh.png"),
    fullPage: true,
  });
});

test("a new browser tab starts in Paper mode and rejects malformed environment identifiers", async ({
  page,
}) => {
  await page.goto("/?env=wrong%2Fscope");
  await expect(page.getByLabel("当前部署环境")).toHaveValue("dev");
  await expect(page.getByTestId("workspace-trading-mode")).toContainText(
    "Paper",
  );
  await page.getByRole("link", { name: "Workflow", exact: true }).click();
  await page
    .getByRole("button", { name: "新建 Workflow", exact: true })
    .click();
  await expect(page.getByLabel("交易模式", { exact: true })).toHaveValue(
    "paper",
  );
});

test("storage write failure cannot leave Live request headers behind a Paper indicator", async ({
  page,
}) => {
  await page.addInitScript(() => {
    sessionStorage.setItem("sigbot.trading-mode", "live");
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === "sigbot.trading-mode")
        throw new DOMException("Storage unavailable", "QuotaExceededError");
      original.call(this, key, value);
    };
  });
  await page.goto("/");
  await expect(page.getByTestId("workspace-trading-mode")).toContainText(
    "Live",
  );
  await page.getByRole("button", { name: "个人菜单", exact: true }).click();
  await page.getByTestId("set-paper-mode").click();
  await expect(page.getByTestId("workspace-trading-mode")).toContainText(
    "Paper",
  );
  await page.keyboard.press("Escape");
  const pending = page.waitForRequest(
    (request) => new URL(request.url()).pathname === "/api/v1/market",
  );
  await page.getByRole("link", { name: "市场行情", exact: true }).click();
  expect((await pending).headers()["x-sigbot-execution-mode"]).toBe("paper");
});

test("personal menu stays compact with stable language labels and icon-only themes", async ({
  page,
}, testInfo) => {
  test.skip(
    !(await authguardEnabled(page)),
    "requires a deployment with AuthGuard integration",
  );
  await page.goto("/");
  await page.getByRole("button", { name: "个人菜单", exact: true }).click();
  const menu = page.locator(".profile-menu");
  expect((await menu.boundingBox())!.width).toBeLessThanOrEqual(242);
  await expect(page.getByTestId("locale-zh_CN")).toHaveAccessibleName(
    "简体中文",
  );
  await expect(page.getByTestId("locale-zh_CN")).toHaveCSS("font-size", "0px");
  await expect(page.getByTestId("locale-en_US")).toHaveText("EN");
  await expect(page.getByTestId("theme-dark")).toHaveCSS("font-size", "0px");
  await expect(page.getByTestId("theme-light")).toHaveCSS("font-size", "0px");
  await expect(page.getByTestId("theme-dark")).toHaveAccessibleName("深色");
  await page.screenshot({
    path: testInfo.outputPath("profile-compact-zh.png"),
    fullPage: true,
  });
  await page.getByTestId("locale-en_US").click();
  await expect(page.getByTestId("locale-zh_CN")).toHaveAccessibleName(
    "简体中文",
  );
  await expect(page.getByTestId("locale-zh_CN")).toHaveCSS("font-size", "0px");
  await expect(page.getByTestId("locale-en_US")).toHaveText("EN");
  await expect(page.getByTestId("theme-dark")).toHaveAccessibleName("Dark");
  expect((await menu.boundingBox())!.width).toBeLessThanOrEqual(242);
  await page.screenshot({
    path: testInfo.outputPath("profile-compact-en.png"),
    fullPage: true,
  });
  expect(
    await page
      .getByTestId("locale-zh_CN")
      .evaluate((e) => getComputedStyle(e, "::after").content),
  ).toBe('"中文"');
  await expect(
    page.locator('[data-testid="locale-switch"] button:visible'),
  ).toHaveCount(2);
  await page.getByTestId("locale-en_US").focus();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(page.locator(".profile-button")).toBeFocused();
  await page.locator(".profile-button").click();
  await expect(page.getByTestId("authguard-menu-theme")).toBeVisible();
  await page.getByRole("heading", { name: "Overview", exact: true }).click();
  await expect(menu).toHaveCount(0);
});

test("management navigation preserves the unsaved workspace on return", async ({
  page,
}) => {
  test.skip(
    !(await authguardEnabled(page)),
    "requires a deployment with AuthGuard integration",
  );
  await page.goto("/#workflows");
  await page
    .getByRole("button", { name: "新建 Workflow", exact: true })
    .click();
  await page
    .getByLabel("Workflow 名称", { exact: true })
    .fill("Unsaved quant strategy");
  await page
    .getByRole("button", { name: "添加 Datafeed", exact: true })
    .click();
  await page.getByRole("button", { name: "个人菜单", exact: true }).click();
  await page.getByTestId("authguard-menu-access-management").click();
  await page.getByRole("button", { name: "返回工作台", exact: true }).click();
  await expect(page.getByLabel("Workflow 名称", { exact: true })).toHaveValue(
    "Unsaved quant strategy",
  );
  await expect(page.locator(".react-flow__node")).toHaveCount(1);
  expect(
    await page.evaluate(
      () =>
        performance
          .getEntriesByType("resource")
          .filter((e) =>
            e.name.includes("/auth/assets/authguard-remoteEntry.js"),
          ).length,
    ),
  ).toBe(1);
});

test("Hosted Login carries only a safe query route and restores the workspace hash", async ({
  page,
}) => {
  test.skip(
    !(await authguardEnabled(page)),
    "requires a deployment with AuthGuard integration",
  );
  await page.goto("/?env=research_42#workflows");
  await page.getByRole("button", { name: "个人菜单", exact: true }).click();
  const href = await page
    .getByRole("menuitem", { name: "登录工作台", exact: true })
    .getAttribute("href");
  const destination = new URL(href!, "http://localhost").searchParams.get(
    "return_to",
  )!;
  const safe = new URL(destination, "http://localhost");
  expect(safe.hash).toBe("");
  expect(safe.searchParams.get("sigbot_page")).toBe("workflows");
  await page.goto(destination);
  await expect(
    page.getByRole("heading", { name: "Workflow", exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("当前部署环境")).toHaveValue("research_42");
  expect(new URL(page.url()).hash).toBe("#workflows");
  expect(new URL(page.url()).searchParams.has("sigbot_page")).toBe(false);
});

test("standalone deep links and settings never load AuthGuard", async ({
  page,
}, testInfo) => {
  const calls: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/auth/") || path.startsWith("/.well-known/"))
      calls.push(path);
  });
  test.skip(await authguardEnabled(page), "requires standalone mode");
  await page.goto("/#access-management");
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "个人菜单", exact: true }).click();
  await page.getByTestId("theme-light").click();
  await expect(page.getByLabel("访问令牌")).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("standalone-settings.png"),
    fullPage: true,
  });
  expect(calls).toEqual([]);
});
