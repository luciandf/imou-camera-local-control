# Acknowledgments and provenance

`imou_dvrip.py` was supplied by this repository's maintainer as the locally
verified IPC-F42FE DVRIP client. The supplied source identifies protocol and
hashing research from:

- [mcw0/DahuaConsole](https://github.com/mcw0/DahuaConsole) — Dahua login protocol (upstream MIT-licensed).
- [haicenhacks/DahuaHashCreator](https://github.com/haicenhacks/DahuaHashCreator) — description of the legacy Dahua hash algorithm.

The project implements a local interoperability workflow. It does not
redistribute the above repositories or any vendor firmware, decompiled
libraries, or camera credentials. Those projects' licenses and authorship are
independent from this repository's MIT license. If portions of this helper were
copied verbatim from another project, verify that project's redistribution
terms and retain any required notices before republishing.

**Security:** DVRIP traffic and camera login credentials should remain on a
trusted network. Never port-forward TCP/37777.
