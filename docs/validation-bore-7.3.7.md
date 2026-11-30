# BORE 7.0.1 / 7.0.1r2 equivalence candidate for Linux 7.3.7

Review date: 2026-11-30. Scope: exact final stable Linux v7.3.7, commit c75c928bb4af01748aa107d9fb254e7ac79c49a9, annotated tag e1447e1265ee1fd287d6caa579bc766627ff8123 (GitHub reports valid signature). No other kernel patchlevel is authorized by this extension. Base project commit 63d7b8f2998d7b14fb0e66af805a03dc64f20383. The build rejects a different v7.3.7 checkout before applying any patch.

Upstream BORE HEAD: 575c13bd2d8a0d96a2d445a87d5a71d20890b631. Full recursive tree was non-truncated; no 7.3-specific r2 file exists. Native candidate: patches/testing/0001-linux7.3-rc2-bore-7.0.1.patch, blob 004a7a3662c2cb1bafacd907e30648d829aa60b3, SHA256 59349771e5cde001b5456b29b9d302f5dca9cdbe60beb43d1161a85b21c1a82d. Latest r2 reference: patches/testing/0001-linux7.2-rc1-bore-7.0.1r2.patch, blob 0ee25387b4da8d975af60d5c47b681d0d3146807, SHA256 2139a85722763041400ed609c27e598e4242cfe11342fe9b983d79fc515dc91d. SHA256 values recalculated from the UTF-8 patch contents returned by the GitHub connector; they match the previously authenticated raw patch values. The sched_ext coexistence source also matches SHA256 cdf138cdb94fcb4e2988bd7d2873a51522fdb7212ec314fde202facaf8210b5c.

Compared 7.2 r2 against its 7.0.1 predecessor from 1cbcd7e7e73493ccd5cce0e3daddb4fcf5c54234 (blob 765ef3e5b740c29134f977e60fb06cbf5650fe12). All retained diff sections match; the last section differs only by the mail signature trailer. The removed sections are localversion and scripts/setlocalversion, both absent from the official 7.3 native variant. The lock keeps project_version=7.0.1 and records latest_reviewed_revision=7.0.1r2 separately, with both source hashes and the exact reviewed kernel commit. The next rN and unreviewed kernel 7.3.8 remain outside the exception.

## Exact source-context review (preliminary)

All 45 existing-file hunk preimages of the native BORE patch were found in order in the exact Linux v7.3.7 source files fetched using the GitHub connector. The two new-file paths returned 404 as expected. Four relevant files differ from v7.3.6, so this review was not based solely on a matching major/minor version. The following are the v7.3.7 Git blob identities and the number of matched preimages:

| File | Git blob | Hunks |
|---|---|---:|
| include/linux/sched.h | bdfd662e2c37bc7b5ecbe51450f24f1eeb2c1c7f | 2 |
| init/Kconfig | ad592fdf29af4f8e1040d4d695fc845d583eff04 | 1 |
| kernel/Kconfig.hz | ce1435cb08b1ecd7f800442e886c2d8270afeb18 | 1 |
| kernel/exit.c | 25a68e1a960529dbeb2dd3f966d81a21f8fe1399 | 1 |
| kernel/fork.c | ddd3dbc0850b783f0f81310f42179544011d6d45 | 3 |
| kernel/futex/waitwake.c | d4483d15d30a5d3fa2d4968338a3542313a40cf7 | 2 |
| kernel/sched/Makefile | b1f1a367034ff6a54ef75f253eae17541e7a3496 | 1 |
| kernel/sched/build_utility.c | e2cf3b08d4e959d5d00f404375c98a3a3be7040d | 1 |
| kernel/sched/core.c | 645111c09d7ea44830e266bf393151325b9cfc49 | 3 |
| kernel/sched/debug.c | 72236db67983b35c2f5654e06e3dc2ae3fe2d6b3 | 5 |
| kernel/sched/fair.c | d1ea0e53f1657e4debc79094d017c237b033ffc8 | 23 |
| kernel/sched/sched.h | b345f62263b3e95a2a333db0de6d7c9fb18ab05f | 2 |

New files: include/linux/sched/bore.h, kernel/sched/bore.c. This is an ordered text-preimage check, not a git apply --check, semantic runtime test, or compilation. Local Git checkout was blocked by DNS (Could not resolve host: github.com). No local compilation or regression suite is claimed. Full PR CI must run in package mode on the exact PR HEAD and report actual kernel v7.3.7, patch application, regression tests, integrity, Full-LTO, required features/modules, and packaging success before merge. No release publication is authorized by this draft.
