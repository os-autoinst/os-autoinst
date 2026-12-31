# X11 search needle and o3 screenshots

`search-openqa-search-20240611.json` and `.png` come from
<https://github.com/os-autoinst/os-autoinst-needles-openQA> at commit
`81fa603c3bc7192ced1d07e95c187333a1fa7093`, which is MIT licensed (see that
repository's `README.md`); MIT is compatible with this GPL-2.0-or-later project.

`o3-6383653-search-2.png` is the screenshot that matched the Search link, and
`o3-6383653-search-3.png` is the next screenshot of openQA job 6383653
<https://openqa.opensuse.org/tests/6383653> (worker 517, engine
`feature/059_s16_x11_click` `fb8564cb7`). The click at 733/119 opened the search
form, and the pointer stayed on the link, so its hover styling no longer matches
the needle.

`o3-6383510-search-4.png` is the after-click screenshot of the legacy control
job 6383510 <https://openqa.opensuse.org/tests/6383510> (worker 1815, upstream
os-autoinst master `8b5769217`), where the pointer was parked away from the link
after the click, so the needle matches again.
