"""Run with python tests/motion.py while demo.py is serving locally. Needs Chromium and Playwright."""

from shutil import which

from playwright.sync_api import expect, sync_playwright


def check(browser, width, height):
    phone = width <= 760
    page = browser.new_page(viewport={"width": width, "height": height}, has_touch=phone, is_mobile=phone)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(3500)
    page.add_init_script("""(() => {
        window.entries=[];
        const animate=Element.prototype.animate;
        Element.prototype.animate=function(frames,options){
            if (this.classList.contains('card')) window.entries.push([this.dataset.key,options.delay]);
            return animate.call(this,frames,options);
        };
    })()""")
    page.goto("http://127.0.0.1:3000/", wait_until="networkidle")
    expect(page.locator("#notice")).to_contain_text("Demo store")
    expect(page.locator(".card").nth(1)).to_be_visible()
    first = page.evaluate("window.entries")
    assert first[0][1] == 0 and first[1][1] > 0
    page.wait_for_timeout(800)

    def scroll(pos):
        page.evaluate("y=>window.scrollTo(0,y)", pos)
        page.wait_for_timeout(415)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    def docked():
        assert page.evaluate("""() => {
            const rect=s=>document.querySelector(s).getBoundingClientRect();
            const gap=rect('.category-strip').top-rect('header').bottom;
            return gap>=8 && gap<13;
        }""")

    scroll(134)
    assert page.evaluate("parseFloat(document.querySelector('.hero').style.getPropertyValue('--exit'))>0")
    assert page.evaluate("document.documentElement.classList.contains('compact')")
    scroll(610)
    docked()
    expect(page.locator(".to-top")).to_be_visible()
    assert page.evaluate("window.entries.length") > len(first)
    assert page.evaluate("0 < +document.querySelector('.track').style.strokeDashoffset")
    scroll(525)
    docked()
    if phone:
        assert not page.evaluate("document.documentElement.classList.contains('compact')")
    page.locator(".to-top").click()
    expect(page.locator("html.raised")).to_have_count(0)
    # The shadow fades at 6px. Wait for native smooth scrolling to finish.
    page.wait_for_timeout(450)
    assert page.evaluate("window.scrollY===0")
    expect(page.locator(".to-top")).to_be_hidden()
    page.locator('[data-act="browse"]').click()
    page.wait_for_timeout(800)
    assert page.evaluate("""() => {
        const edge = document.querySelector('header').getBoundingClientRect().bottom;
        const end = document.querySelector('.hero').getBoundingClientRect().bottom;
        return end <= edge + 1 && edge-end<4;
    }""")
    page.locator(".card .save").first.click()
    page.wait_for_timeout(220)
    assert page.evaluate("""()=>{
        const ids=entries.map(e=>e[0]);
        return ids.length===new Set(ids).size;
    }""")
    scroll(800)
    page.locator(".chip", has_text="Streaming").click()
    expect(page.locator("#catalog-title")).to_have_text("Streaming")
    page.wait_for_timeout(700)
    assert page.evaluate("""() => {
        const rect=s=>document.querySelector(s).getBoundingClientRect();
        return rect('.card').top>rect('.category-strip').bottom && rect('.card').top<innerHeight;
    }""")
    page.emulate_media(reduced_motion="reduce")
    page.reload(wait_until="networkidle")
    scroll(620)
    assert page.evaluate("window.entries.length===0")
    assert page.evaluate("document.getAnimations().length===0")
    assert page.evaluate("getComputedStyle(document.querySelector('.art')).translate==='none'")
    page.locator(".to-top").click()
    assert page.evaluate("window.scrollY===0")
    assert not errors, errors
    page.close()
    print(width, height, "OK")


if __name__ == "__main__":
    with sync_playwright() as pl:
        browser = pl.chromium.launch(executable_path=which("chromium"))
        for width, height in [(1280, 832), (390, 844), (320, 680)]:
            check(browser, width, height)
        browser.close()
