# X11 login needle and failing o3 screenshots

`openqa-login-20200106.json` and `.png` come from
<https://github.com/os-autoinst/os-autoinst-needles-openQA> at commit
`81fa603c3bc7192ced1d07e95c187333a1fa7093`, which is MIT licensed (see that
repository's `README.md`); MIT is compatible with this GPL-2.0-or-later project.
The same holds for `openqa-logged-in-match_level-20240611.json` and `.png`.

`o3-6383412-login-1.png` is the screenshot that matched the Login link, and
`o3-6383412-login-2.png` is the next screenshot of openQA job 6383412
<https://openqa.opensuse.org/tests/6383412> (worker 493, engine
`feature/059_s15_x11_needle`). The click at 987/118 was sent with button mask 0,
so the second screenshot still shows the unlogged-in page.

`o3-6383510-login-2.png` is the after-click screenshot of the legacy control job
6383510 <https://openqa.opensuse.org/tests/6383510> (worker 1815, upstream
os-autoinst master `8b5769217`), which matches `openqa-logged-in`.

`o3-6383157-login-2.png` is the failing screenshot of openQA job 6383157 on
<https://openqa.opensuse.org/tests/6383157> (worker 494, engine
`feature/059_s14_root_console`). It is included only as a regression fixture.
