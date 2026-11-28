# Accessibility verification

The Playwright accessibility suites run axe-core against every major console
view (live queue, signal detail, supervisor, and admin) and every mobile web
screen (onboarding, home, report type, location, details, and status). Any axe
violation with `critical` or `serious` impact fails the test and CI job. The
console suite also explicitly checks the color-contrast rule in light and dark
themes. Both apps are checked at narrow viewports approximating 200% zoom; the
console suite verifies the reduced-motion CSS behavior. The keyboard scenario
uses only Tab, J, Enter, and C to navigate to a signal and record a decision,
and verifies polite and assertive live-region announcements.

Run locally:

```sh
npm ci
npx playwright install chromium
npm run test:e2e --workspace @kibichi/console
npm run test:e2e --workspace @kibichi/mobile
```

The mobile Playwright command exports the Expo web app before starting its
static test server. Axe tests supplement, but do not replace, manual assistive
technology checks.

## Manual NVDA checklist (Windows)

- Use current NVDA with Firefox and Chrome. Start at the top of the console
  and mobile web app; verify page title, language, headings, landmarks, and
  skip-to-content behavior.
- On the console, use Tab/Shift+Tab to inspect the visible focus order and
  focus indicator. Use J/K and Enter on queue cards, then C to record a
  credible decision; repeat the action using the named buttons.
- Confirm each signal card announces incident, score label/value, trust flag,
  age, channel, reasons, and location without depending on color or icon alone.
- Receive a normal and a top-priority signal. Confirm the normal announcement
  is polite and the urgent one interrupts via the assertive live region.
- Open signal detail. Review transcript updates as a log, map text alternative,
  evidence, missing evidence, question, decision reason, and decision result.
- Open Supervisor and Admin with appropriate roles. Check tables, charts,
  configuration diffs, and approval controls; verify the operator role cannot
  access Admin.
- On mobile web, complete onboarding anonymously, report type, location,
  text-only details, and status. Verify every control has a useful name and
  that the status is announced after submission.
- Set browser zoom to 200% and Windows text scaling to 200%. Check that content
  reflows, remains reachable, and does not require horizontal scrolling.
- Enable Windows contrast themes and verify focus, borders, selected states,
  errors, and status remain perceivable.

## Manual VoiceOver checklist (iOS/macOS)

- Test the mobile app on iOS with VoiceOver and the mobile web build in Safari;
  test the console in Safari on macOS. Verify the app/page title and landmark
  navigation first.
- Swipe through onboarding, anonymous continuation, emergency actions, report
  type choices, both location summaries, text-only switch, attachment actions,
  and status. Confirm controls announce role, selected/value state, and
  localized English/Bulgarian labels.
- Complete a report with VoiceOver gestures only, including confirming a
  detected position or entering a different pin. Confirm the two positions
  remain separately announced.
- In the console, use Tab and keyboard shortcuts with VoiceOver enabled.
  Confirm live updates do not repeatedly steal focus, while priority updates
  are announced; verify decision feedback and return-focus behavior.
- Increase Dynamic Type / Safari page zoom and use Reduce Motion. Confirm
  layouts reflow, no action is clipped, and nonessential animation is removed.
- Repeat the checks in both supported app languages and in console light and
  dark themes. Report any mismatch between the visual, accessible name, and
  spoken status.

Record browser/OS versions, screen-reader version, language, route, exact
steps, and spoken output when filing an issue. Do not include real caller
information in test recordings or screenshots.
