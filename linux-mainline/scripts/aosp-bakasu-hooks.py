#!/usr/bin/env python3
"""Apply the BakaSU manual-hook patches to a Linux 7.0 kernel tree.

BakaSU checks every manual hook with kernel/tools/manual_hook_check.mk at
build time.  This script patches exactly the locations required for Linux
7.0+ (see https://bakasu.org/guide/manual-integrate):

  * fs/stat.c        -> ksu_handle_stat / ksu_handle_newfstat_ret /
                        ksu_handle_fstat64_ret
  * fs/exec.c        -> do_execveat_common (7.0+ CLASS(bprm) variant)
  * fs/open.c        -> faccessat
  * kernel/reboot.c  -> reboot
  * fs/read_write.c  -> read (CONFIG_KSU_MANUAL_HOOK_AUTO_INITRC_HOOK=n)
  * kernel/sys.c     -> __sys_setresuid (>= 6.8 manual setuid hook)

Static SELinux export patches are intentionally NOT applied: the AOSP
fragment enables CONFIG_KALLSYMS_ALL=y, which makes BakaSU skip them.

The script is idempotent: a second run verifies the markers and exits 0.
"""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(text: str, old: str, new: str, what: str) -> str:
    count = text.count(old)
    if count != 1:
        raise SystemExit(
            f"error: {what}: expected exactly 1 match, found {count}"
        )
    return text.replace(old, new, 1)


# ---------------------------------------------------------------------------
# fs/stat.c
# ---------------------------------------------------------------------------
STAT_EXTERN_OLD = """\treturn cp_new_stat(&stat, statbuf);
}

#if !defined(__ARCH_WANT_STAT64) || defined(__ARCH_WANT_SYS_NEWFSTATAT)
SYSCALL_DEFINE4(newfstatat, int, dfd, const char __user *, filename,
"""

STAT_EXTERN_NEW = """\treturn cp_new_stat(&stat, statbuf);
}

#ifdef CONFIG_KSU_MANUAL_HOOK
__attribute__((hot))
extern int ksu_handle_stat(int *dfd, const char __user **filename_user,
\t\t\t\tint *flags);

extern void ksu_handle_newfstat_ret(unsigned int *fd, struct stat __user **statbuf_ptr);
#if defined(__ARCH_WANT_STAT64) || defined(__ARCH_WANT_COMPAT_STAT64)
extern void ksu_handle_fstat64_ret(unsigned long *fd, struct stat64 __user **statbuf_ptr);
#endif
#endif

#if !defined(__ARCH_WANT_STAT64) || defined(__ARCH_WANT_SYS_NEWFSTATAT)
SYSCALL_DEFINE4(newfstatat, int, dfd, const char __user *, filename,
"""

STAT_NEWFSTATAT_OLD = """SYSCALL_DEFINE4(newfstatat, int, dfd, const char __user *, filename,
\t\tstruct stat __user *, statbuf, int, flag)
{
\tstruct kstat stat;
\tint error;

\terror = vfs_fstatat(dfd, filename, &stat, flag);"""

STAT_NEWFSTATAT_NEW = """SYSCALL_DEFINE4(newfstatat, int, dfd, const char __user *, filename,
\t\tstruct stat __user *, statbuf, int, flag)
{
\tstruct kstat stat;
\tint error;

#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_stat(&dfd, &filename, &flag);
#endif

\terror = vfs_fstatat(dfd, filename, &stat, flag);"""

STAT_NEWFSTAT_OLD = """SYSCALL_DEFINE2(newfstat, unsigned int, fd, struct stat __user *, statbuf)
{
\tstruct kstat stat;
\tint error;

\terror = vfs_fstat(fd, &stat);
\tif (unlikely(error))
\t\treturn error;

\treturn cp_new_stat(&stat, statbuf);
}"""

STAT_NEWFSTAT_NEW = """SYSCALL_DEFINE2(newfstat, unsigned int, fd, struct stat __user *, statbuf)
{
\tstruct kstat stat;
\tint error;

\terror = vfs_fstat(fd, &stat);
\tif (unlikely(error))
\t\treturn error;

\terror = cp_new_stat(&stat, statbuf);
#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_newfstat_ret(&fd, &statbuf);
#endif
\treturn error;
}"""

STAT_FSTAT64_OLD = """\tif (!error)
\t\terror = cp_new_stat64(&stat, statbuf);

\treturn error;
}

SYSCALL_DEFINE4(fstatat64,"""

STAT_FSTAT64_NEW = """\tif (!error)
\t\terror = cp_new_stat64(&stat, statbuf);

#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_fstat64_ret(&fd, &statbuf);
#endif

\treturn error;
}

SYSCALL_DEFINE4(fstatat64,"""

STAT_FSTATAT64_OLD = """SYSCALL_DEFINE4(fstatat64, int, dfd, const char __user *, filename,
\t\tstruct stat64 __user *, statbuf, int, flag)
{
\tstruct kstat stat;
\tint error;

\terror = vfs_fstatat(dfd, filename, &stat, flag);"""

STAT_FSTATAT64_NEW = """SYSCALL_DEFINE4(fstatat64, int, dfd, const char __user *, filename,
\t\tstruct stat64 __user *, statbuf, int, flag)
{
\tstruct kstat stat;
\tint error;

#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_stat(&dfd, &filename, &flag);
#endif

\terror = vfs_fstatat(dfd, filename, &stat, flag);"""


# ---------------------------------------------------------------------------
# fs/exec.c  (Linux 7.0+ do_execveat_common with CLASS(bprm, bprm))
# ---------------------------------------------------------------------------
EXEC_EXTERN_OLD = """static int do_execveat_common(int fd, struct filename *filename,
\t\t\t      struct user_arg_ptr argv,
"""

EXEC_EXTERN_NEW = """#ifdef CONFIG_KSU_MANUAL_HOOK
__attribute__((hot))
extern int ksu_handle_execveat(int *fd, struct filename **filename_ptr,
\t\t\t\tvoid *argv, void *envp, int *flags);
__attribute__((hot))
extern int ksu_handle_post_execveat(int *fd, struct filename **filename_ptr,
\t\t\t\tvoid *argv, void *envp, int *flags, int *retval);
#endif

static int do_execveat_common(int fd, struct filename *filename,
\t\t\t      struct user_arg_ptr argv,
"""

EXEC_BODY_OLD = """\t/* We're below the limit (still or again), so we don't want to make
\t * further execve() calls fail. */
\tcurrent->flags &= ~PF_NPROC_EXCEEDED;

\tCLASS(bprm, bprm)(fd, filename, flags);
\tif (IS_ERR(bprm))
\t\treturn PTR_ERR(bprm);

\tretval = count(argv, MAX_ARG_STRINGS);
\tif (retval < 0)
\t\treturn retval;
\tbprm->argc = retval;

\tretval = count(envp, MAX_ARG_STRINGS);
\tif (retval < 0)
\t\treturn retval;
\tbprm->envc = retval;

\tretval = bprm_stack_limits(bprm);
\tif (retval < 0)
\t\treturn retval;

\tretval = copy_string_kernel(bprm->filename, bprm);
\tif (retval < 0)
\t\treturn retval;
\tbprm->exec = bprm->p;

\tretval = copy_strings(bprm->envc, envp, bprm);
\tif (retval < 0)
\t\treturn retval;

\tretval = copy_strings(bprm->argc, argv, bprm);
\tif (retval < 0)
\t\treturn retval;

\t/*
\t * When argv is empty, add an empty string ("") as argv[0] to
\t * ensure confused userspace programs that start processing
\t * from argv[1] won't end up walking envp. See also
\t * bprm_stack_limits().
\t */
\tif (bprm->argc == 0) {
\t\tretval = copy_string_kernel("", bprm);
\t\tif (retval < 0)
\t\t\treturn retval;
\t\tbprm->argc = 1;

\t\tpr_warn_once("process '%s' launched '%s' with NULL argv: empty string added\\n",
\t\t\t     current->comm, bprm->filename);
\t}

\treturn bprm_execve(bprm);
}"""

EXEC_BODY_NEW = """\t/* We're below the limit (still or again), so we don't want to make
\t * further execve() calls fail. */
\tcurrent->flags &= ~PF_NPROC_EXCEEDED;

#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_execveat(&fd, &filename, &argv, &envp, &flags);
#endif

\tCLASS(bprm, bprm)(fd, filename, flags);
\tif (IS_ERR(bprm)) {
\t\tretval = PTR_ERR(bprm);
\t\tgoto out_ret;
\t}

\tretval = count(argv, MAX_ARG_STRINGS);
\tif (retval < 0)
\t\tgoto out_ret;
\tbprm->argc = retval;

\tretval = count(envp, MAX_ARG_STRINGS);
\tif (retval < 0)
\t\tgoto out_ret;
\tbprm->envc = retval;

\tretval = bprm_stack_limits(bprm);
\tif (retval < 0)
\t\tgoto out_ret;

\tretval = copy_string_kernel(bprm->filename, bprm);
\tif (retval < 0)
\t\tgoto out_ret;
\tbprm->exec = bprm->p;

\tretval = copy_strings(bprm->envc, envp, bprm);
\tif (retval < 0)
\t\tgoto out_ret;

\tretval = copy_strings(bprm->argc, argv, bprm);
\tif (retval < 0)
\t\tgoto out_ret;

\t/*
\t * When argv is empty, add an empty string ("") as argv[0] to
\t * ensure confused userspace programs that start processing
\t * from argv[1] won't end up walking envp. See also
\t * bprm_stack_limits().
\t */
\tif (bprm->argc == 0) {
\t\tretval = copy_string_kernel("", bprm);
\t\tif (retval < 0)
\t\t\tgoto out_ret;
\t\tbprm->argc = 1;

\t\tpr_warn_once("process '%s' launched '%s' with NULL argv: empty string added\\n",
\t\t\t     current->comm, bprm->filename);
\t}

\tretval = bprm_execve(bprm);
out_ret:
#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_post_execveat(&fd, &filename, &argv, &envp, &flags, &retval);
#endif
\treturn retval;
}"""


# ---------------------------------------------------------------------------
# fs/open.c
# ---------------------------------------------------------------------------
OPEN_OLD = """SYSCALL_DEFINE3(faccessat, int, dfd, const char __user *, filename, int, mode)
{
\treturn do_faccessat(dfd, filename, mode, 0);
}"""

OPEN_NEW = """#ifdef CONFIG_KSU_MANUAL_HOOK
__attribute__((hot))
extern int ksu_handle_faccessat(int *dfd, const char __user **filename_user,
\t\t\t\tint *mode, int *flags);
#endif

SYSCALL_DEFINE3(faccessat, int, dfd, const char __user *, filename, int, mode)
{
#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_faccessat(&dfd, &filename, &mode, NULL);
#endif
\treturn do_faccessat(dfd, filename, mode, 0);
}"""


# ---------------------------------------------------------------------------
# kernel/reboot.c
# ---------------------------------------------------------------------------
REBOOT_OLD = """SYSCALL_DEFINE4(reboot, int, magic1, int, magic2, unsigned int, cmd,
\t\tvoid __user *, arg)
{
\tstruct pid_namespace *pid_ns = task_active_pid_ns(current);
\tchar buffer[256];
\tint ret = 0;

\t/* We only trust the superuser with rebooting the system. */"""

REBOOT_NEW = """#ifdef CONFIG_KSU_MANUAL_HOOK
extern int ksu_handle_sys_reboot(int magic1, int magic2, unsigned int cmd, void __user **arg);
#endif

SYSCALL_DEFINE4(reboot, int, magic1, int, magic2, unsigned int, cmd,
\t\tvoid __user *, arg)
{
\tstruct pid_namespace *pid_ns = task_active_pid_ns(current);
\tchar buffer[256];
\tint ret = 0;

#ifdef CONFIG_KSU_MANUAL_HOOK
\tksu_handle_sys_reboot(magic1, magic2, cmd, &arg);
#endif

\t/* We only trust the superuser with rebooting the system. */"""


# ---------------------------------------------------------------------------
# fs/read_write.c
# ---------------------------------------------------------------------------
READ_OLD = """SYSCALL_DEFINE3(read, unsigned int, fd, char __user *, buf, size_t, count)
{
\treturn ksys_read(fd, buf, count);
}"""

READ_NEW = """#ifdef CONFIG_KSU_MANUAL_HOOK
extern bool ksu_init_rc_hook __read_mostly;
extern __attribute__((cold)) int ksu_handle_sys_read(unsigned int fd,
\t\t\t\tchar __user **buf_ptr, size_t *count_ptr);
#endif

SYSCALL_DEFINE3(read, unsigned int, fd, char __user *, buf, size_t, count)
{
#ifdef CONFIG_KSU_MANUAL_HOOK
\tif (unlikely(ksu_init_rc_hook))
\t\tksu_handle_sys_read(fd, &buf, &count);
#endif
\treturn ksys_read(fd, buf, count);
}"""


# ---------------------------------------------------------------------------
# kernel/sys.c
# ---------------------------------------------------------------------------
SYS_SETRESUID_OLD = """long __sys_setresuid(uid_t ruid, uid_t euid, uid_t suid)
{
\tstruct user_namespace *ns = current_user_ns();
\tconst struct cred *old;
\tstruct cred *new;
\tint retval;
\tkuid_t kruid, keuid, ksuid;
\tbool ruid_new, euid_new, suid_new;

\tkruid = make_kuid(ns, ruid);"""

SYS_SETRESUID_NEW = """#ifdef CONFIG_KSU_MANUAL_HOOK
extern int ksu_handle_setresuid(uid_t ruid, uid_t euid, uid_t suid);
#endif

long __sys_setresuid(uid_t ruid, uid_t euid, uid_t suid)
{
\tstruct user_namespace *ns = current_user_ns();
\tconst struct cred *old;
\tstruct cred *new;
\tint retval;
\tkuid_t kruid, keuid, ksuid;
\tbool ruid_new, euid_new, suid_new;

#ifdef CONFIG_KSU_MANUAL_HOOK
\t(void)ksu_handle_setresuid(ruid, euid, suid);
#endif

\tkruid = make_kuid(ns, ruid);"""


PATCHES = [
    ("fs/stat.c", [
        (STAT_EXTERN_OLD, STAT_EXTERN_NEW, "stat extern block"),
        (STAT_NEWFSTATAT_OLD, STAT_NEWFSTATAT_NEW, "newfstatat hook"),
        (STAT_NEWFSTAT_OLD, STAT_NEWFSTAT_NEW, "newfstat hook"),
        (STAT_FSTAT64_OLD, STAT_FSTAT64_NEW, "fstat64 hook"),
        (STAT_FSTATAT64_OLD, STAT_FSTATAT64_NEW, "fstatat64 hook"),
    ]),
    ("fs/exec.c", [
        (EXEC_EXTERN_OLD, EXEC_EXTERN_NEW, "execveat extern block"),
        (EXEC_BODY_OLD, EXEC_BODY_NEW, "do_execveat_common hooks"),
    ]),
    ("fs/open.c", [
        (OPEN_OLD, OPEN_NEW, "faccessat hook"),
    ]),
    ("kernel/reboot.c", [
        (REBOOT_OLD, REBOOT_NEW, "reboot hook"),
    ]),
    ("fs/read_write.c", [
        (READ_OLD, READ_NEW, "sys_read hook"),
    ]),
    ("kernel/sys.c", [
        (SYS_SETRESUID_OLD, SYS_SETRESUID_NEW, "setresuid hook"),
    ]),
]

# Strings BakaSU's manual_hook_check.mk greps for.
REQUIRED = {
    "fs/stat.c": [
        "ksu_handle_stat",
        "ksu_handle_newfstat_ret",
        "ksu_handle_fstat64_ret",
    ],
    "fs/exec.c": ["ksu_handle_execveat", "ksu_handle_post_execveat"],
    "fs/open.c": ["ksu_handle_faccessat"],
    "kernel/reboot.c": ["ksu_handle_sys_reboot"],
    "fs/read_write.c": ["ksu_handle_sys_read"],
    "kernel/sys.c": ["ksu_handle_setresuid"],
}


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])
    if not (root / "Makefile").is_file():
        raise SystemExit(f"error: {root} is not a kernel tree")

    ver = root / "Makefile"
    mk = ver.read_text(encoding="utf-8", errors="replace")
    if "VERSION = 7" not in [line.strip() for line in mk.splitlines()]:
        print(f"note: {root}/Makefile is not Linux 7.x; hook offsets may differ")

    for rel, patches in PATCHES:
        p = root / rel
        if not p.is_file():
            raise SystemExit(f"error: missing {p}")
        text = p.read_text(encoding="utf-8")
        changed = False
        all_applied = True
        for old, new, what in patches:
            if new in text:
                continue
            all_applied = False
            if old not in text:
                raise SystemExit(
                    f"error: {rel}: {what}: anchor not found (kernel source changed?)"
                )
            text = replace_once(text, old, new, f"{rel}: {what}")
            changed = True
        if changed:
            p.write_bytes(text.encode("utf-8"))
            print(f"  {rel}: patched")
        elif all_applied:
            print(f"  {rel}: already patched")

    # Final verification mirroring BakaSU manual_hook_check.mk.
    bad = []
    for rel, needles in REQUIRED.items():
        text = (root / rel).read_text(encoding="utf-8")
        for needle in needles:
            if needle not in text:
                bad.append(f"{rel}: missing {needle}")
    for rel in ("fs/read_write.c", "security/selinux/hooks.c"):
        text = (root / rel).read_text(encoding="utf-8")
        for incompatible in ("ksu_vfs_read_hook", "is_ksu_transition"):
            if incompatible in text:
                bad.append(f"{rel}: incompatible marker {incompatible}")
    if bad:
        raise SystemExit("error: BakaSU hook verification failed:\n  " + "\n  ".join(bad))

    print("BakaSU manual hooks present in all required files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
