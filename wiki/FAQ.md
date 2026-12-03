# FAQ

**Does Dubbarr change anything right after I install it?**
No. It starts in **Dry run** and doesn't act on anything until you monitor it in Dubbarr. Before that it only shows languages.

**Does it change what Sonarr/Radarr monitor?**
No — Dubbarr's monitoring is its own. The only change is re-monitoring an episode right before grabbing its replacement (needed for Sonarr to import it).

**Why not just filter releases by language in Sonarr?**
Release names lie. "Dual Audio" often means Japanese + Portuguese; English dubs get tagged Japanese; some releases only say "MULTi". Dubbarr checks what's actually in the file.

**Will it delete my files?**
Only when it has a better release to replace them with — it always searches first. With media read/write, the original is kept and restored automatically if the replacement doesn't work out.

**Can I keep Japanese audio too?**
Yes — make Japanese a **secondary** language. It's allowed to stay (and kept when stripping), but English is still required.

**Can the primary language be something other than English?**
Yes — any of 30 languages, globally or per filter.

**Does it need a GPU?**
No. Whisper runs on the CPU.

**How do I see how many people use it?**
Download counts are on the [package page](https://github.com/Jetring1992/dubbarr/pkgs/container/dubbarr) (they include your own updates).

**How do I support the project?**
Star the repo, share it, report bugs, and join [Discussions](https://github.com/Jetring1992/dubbarr/discussions).
