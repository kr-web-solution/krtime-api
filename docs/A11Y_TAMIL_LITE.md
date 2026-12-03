# Accessibility · Tamil · Lite Mode checklist

## Accessibility (web)

- [ ] AA contrast on primary text/surfaces (design tokens)
- [ ] Focus visible on controls
- [ ] Forms have labels; errors announced
- [ ] `prefers-reduced-motion` / motion Lite respected
- [ ] No information only by colour

## Tamil (en/ta)

- [x] Employee app `values-ta/strings.xml` seeded (presence notification copy)
- [ ] All admin nav + payroll/payslip strings have `ta` messages
- [ ] No clipped Tamil on employee home / payslip / leave
- [ ] Verify page and public verify copy bilingual where shown

## Lite Mode / low-end Android

- [ ] Auto Lite on low RAM / API ≤ 28
- [ ] Animations shortened or disabled in Lite
- [ ] APK size ≤ 12 MB release budget
- [ ] Cold start ≤ 2 s target on reference device (field measure)
- [ ] FLAG_SECURE on payslip/salary screens

## Sign-off

| Check | Owner | Date | Result |
| --- | --- | --- | --- |
| a11y pass | | | |
| Tamil pass | | | |
| Lite Mode pass | | | |
