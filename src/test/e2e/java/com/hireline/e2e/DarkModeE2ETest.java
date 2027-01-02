package com.hireline.e2e;

import static com.microsoft.playwright.assertions.PlaywrightAssertions.assertThat;
import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;

import org.junit.jupiter.api.Test;

import com.microsoft.playwright.Page;
import com.microsoft.playwright.options.ColorScheme;

/** The pages follow the device's light or dark mode, and their text stays readable in both. */
class DarkModeE2ETest extends E2eSupport {

    /**
     * Every piece of text on the page whose contrast with what is behind it is under 4.5 to 1, and, in dark mode,
     * every box that is still light. Folded details are opened first, so their content counts too. The email preview
     * is a document of its own, shown as it was sent, so it is left out.
     */
    private static final String COLOUR_PROBLEMS = """
            dark => {
                document.querySelectorAll('details').forEach(d => d.open = true);
                const parse = css => { const n = css.match(/[\\d.]+/g).map(Number); return n.length > 3 ? n : [...n, 1]; };
                const over = (top, under) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
                const light = colour => {
                    const [r, g, b] = colour.map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
                    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
                };
                const behind = element => {
                    const layers = [];
                    for (let e = element; e; e = e.parentElement) layers.unshift(parse(getComputedStyle(e).backgroundColor));
                    return layers.reduce((under, layer) => over(layer, under), [255, 255, 255, 1]);
                };
                const problems = new Set();
                let checked = 0;
                for (const e of document.querySelectorAll('body, body *')) {
                    if (!e.getClientRects().length || e.matches('iframe')) continue;
                    const name = e.tagName.toLowerCase() + [...e.classList].map(c => '.' + c).join('');
                    const background = behind(e);
                    if (dark && light(background) > 0.18) problems.add(`${name} is a light box: ${background}`);
                    const field = e.matches('select, textarea, input:not([type=hidden], [type=checkbox], [type=radio])');
                    if (!field && ![...e.childNodes].some(n => n.nodeType === Node.TEXT_NODE && n.data.trim())) continue;
                    const colours = [getComputedStyle(e).color];
                    if (e.placeholder) colours.push(getComputedStyle(e, '::placeholder').color);
                    for (const colour of colours) {
                        checked++;
                        const [low, high] = [light(over(parse(colour), background)), light(background)].sort((a, b) => a - b);
                        const ratio = (high + 0.05) / (low + 0.05);
                        if (ratio < 4.5) problems.add(`${name}: ${colour} on ${background} is ${ratio.toFixed(2)} to 1`);
                    }
                }
                if (checked < 20) problems.add(`only ${checked} texts found: is this the right page?`);
                return [...problems];
            }
            """;

    @Test
    void theDashboardAndACandidatePageFollowTheDevice() {
        long goalId = createApprovedGoal(3);
        long id = uploadResume(goalId, "dark.e2e@example.com");

        step("the dashboard follows the device", () -> {
            page.navigate("/dashboard?goal=" + goalId);
            assertThat(page.getByTestId("funnel-chart")).isVisible();
            followsTheDevice();
        });
        step("the candidate page follows the device", () -> {
            openCandidate(id);
            assertThat(currentStage()).isVisible();
            followsTheDevice();
        });
    }

    /** The open page in light, then dark, then light again, without a reload: only the device's setting changes. */
    private void followsTheDevice() {
        device(ColorScheme.LIGHT);
        looks("rgb(28, 34, 48)", "rgb(246, 247, 250)", false);
        device(ColorScheme.DARK);
        looks("rgb(230, 233, 240)", "rgb(18, 21, 29)", true);
        device(ColorScheme.LIGHT);
        looks("rgb(28, 34, 48)", "rgb(246, 247, 250)", false);
    }

    private void device(ColorScheme scheme) {
        page.emulateMedia(new Page.EmulateMediaOptions().setColorScheme(scheme));
    }

    private void looks(String text, String background, boolean dark) {
        assertThat(page.locator("body")).hasCSS("color", text);
        assertThat(page.locator("body")).hasCSS("background-color", background);
        assertThat((List<?>) page.evaluate(COLOUR_PROBLEMS, dark)).as(dark ? "dark mode" : "light mode").isEmpty();
    }
}
