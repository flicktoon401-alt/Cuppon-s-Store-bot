"""Run with python tests/browser.py while demo.py is serving locally. Requires Playwright and Chromium."""

import secrets
from shutil import which

from playwright.sync_api import expect, sync_playwright


def browse(page):
    page.goto("http://127.0.0.1:3000/", wait_until="networkidle")
    page.set_default_timeout(3500)
    expect(page.locator("#notice")).to_contain_text("Demo store")

    def act(key):
        return page.locator(f'[data-act="{key}"]:visible').first

    def click(key):
        act(key).click()

    def title(text):
        expect(page.locator("#dialog-title")).to_have_text(text)

    def cart_size(n):
        expect(page.locator("[data-count]").first).to_have_text(str(n))

    def enter(field, value):
        page.locator(f"dialog input[name={field}]").fill(value)

    def submit():
        page.locator("dialog form button").click()

    def account(email):
        enter("email", email)
        submit()
        title("Create account")
        enter("name", "Sample Buyer")
        enter("password", "example-password")
        submit()

    click("browse")
    click("more")
    expect(page.locator(".card")).to_have_count(24)
    page.locator(".chip", has_text="Music").click()
    expect(page.locator("#catalog-title")).to_have_text("Music")
    page.locator(".chip").first.click()
    page.locator("#query").fill("Netflix")
    expect(page.locator(".card")).to_have_count(2)
    page.locator("#in-stock").check()
    expect(page.locator(".card")).to_have_count(1)
    page.locator("#sort").select_option("low")
    if page.viewport_size["width"] > 760:
        click("list")
        expect(page.locator("#products")).to_have_class("list")
        click("grid")
    click("save")
    click("saved")
    expect(page.locator(".card")).to_have_count(1)
    click("detail")
    title("Product details")
    click("detailAdd")
    title("Your cart")
    page.locator("dialog [data-act=plus]").click()
    cart_size(2)
    page.locator("dialog [data-act=minus]").click()
    cart_size(1)
    click("checkout")
    title("Sign in")
    email = secrets.token_hex(5) + "@example.invalid"
    account(email)
    title("Review checkout")
    click("pay")
    title("Purchase complete")
    page.locator("dialog [data-act=orders]").click()
    title("My orders")
    click("order")
    title("Order details")
    expect(page.locator("pre")).to_contain_text("DEMO-")
    click("close")
    click("wallet")
    expect(page.locator(".balance")).to_contain_text("45.01")
    click("close")
    click("account")
    click("logout")
    expect(page.locator("#user-label")).to_have_text("Sign in")
    click("account")
    enter("email", email)
    submit()
    title("Welcome back")
    enter("password", "example-password")
    submit()
    expect(page.locator("#user-label")).to_have_text("Sample Buyer")
    page.reload(wait_until="networkidle")
    expect(page.locator("#user-label")).to_have_text("Sample Buyer")
    cart_size(0)
    # Simulate loss of the second receipt AFTER the API accepted the purchase.
    calls = []

    def interrupt(route):
        calls.append(route.request.post_data_json["ref"])
        if len(calls) == 2:
            route.fetch()
            route.fulfill(status=503, json={"ok": False, "error": "Test interruption"})
        else:
            route.continue_()

    page.route("**/w/api/buy", interrupt)
    page.locator(".card").nth(0).locator("[data-act=plus]").click()
    page.locator(".card").nth(1).locator("[data-act=plus]").click()
    click("cart")
    click("checkout")
    click("pay")
    title("Checkout paused")
    cart_size(1)
    page.locator("dialog [data-act=cart]").click()
    click("checkout")
    title("Order already received")
    assert len(calls) == 2 and calls[0] != calls[1]
    cart_size(0)
    page.locator("dialog [data-act=orders]").click()
    expect(page.locator("[data-act=order]")).to_have_count(3)
    print(page.viewport_size, "passed, including interrupted checkout and retry")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=which("chromium"))
        for width, height in [(1366, 820), (390, 844)]:
            page = browser.new_page(viewport=dict(width=width, height=height))
            page.on("pageerror", lambda e: print("JS error", e))
            browse(page)
            page.close()
        browser.close()
