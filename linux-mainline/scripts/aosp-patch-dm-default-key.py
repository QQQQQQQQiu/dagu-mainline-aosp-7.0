#!/usr/bin/env python3
"""Backport Android's dm-default-key target + skip hooks to Linux 7.0.

The dagu vendor fstab mounts /data with
metadata_encryption=aes-256-xts:wrappedkey_v0, which requires the
Android-only "default-key" device-mapper target to wrap the metadata key
in the block layer's inline-encryption context.  Linux 7.0 has the modern
hardware-wrapped blk-crypto key support but not dm-default-key nor the
fscrypt/f2fs hooks that keep file contents from being re-encrypted with
the default metadata key.

This script adds the minimal upstream-integration hooks:
  - include/linux/blk_types.h: bool bi_skip_dm_default_key
  - include/linux/blk-crypto.h: skip helpers + clone propagation
  - include/linux/fscrypt.h: fscrypt_inode_should_skip_dm_default_key()
  - fs/crypto/inline_crypt.c: set/compare the skip flag
  - fs/f2fs/data.c: same for f2fs GC/raw bio paths
  - block/blk-crypto-fallback.c: propagate the flag on bounce clones
  - drivers/md/Kconfig + Makefile: register the new target

The actual dm-default-key.c source is installed by apply-overlays.sh.
Idempotent.
"""
from __future__ import annotations

import sys
from pathlib import Path


def patch(path: Path, old: str, new: str, tag: str) -> None:
    text = path.read_text(encoding="utf-8")
    if tag in text:
        print(f"{path.name}: {tag} already applied")
        return
    if text.count(old) != 1:
        raise SystemExit(
            f"error: {path}: anchor for {tag} not unique "
            f"(found {text.count(old)})"
        )
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"{path.name}: applied {tag}")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])

    # 1. struct bio flag
    patch(
        root / "include/linux/blk_types.h",
        "\tstruct bio_crypt_ctx\t*bi_crypt_context;\n#endif\n",
        "\tstruct bio_crypt_ctx\t*bi_crypt_context;\n#endif\n"
        "\tbool\t\t\tbi_skip_dm_default_key; /* dagu_aosp_dm_default_key */\n",
        "dagu_aosp_dm_default_key",
    )

    # 2. block-layer helpers, right after the inline-encryption block so
    #    struct bio is visible via the unconditional blk_types.h include.
    patch(
        root / "include/linux/blk-crypto.h",
        "#endif /* CONFIG_BLK_INLINE_ENCRYPTION */\n\n"
        "bool __blk_crypto_submit_bio(struct bio *bio);\n",
        "#endif /* CONFIG_BLK_INLINE_ENCRYPTION */\n\n"
        "/* dagu_aosp_dm_default_key: Android dm-default-key skip helpers */\n"
        "static inline void bio_set_skip_dm_default_key(struct bio *bio)\n"
        "{\n"
        "\tbio->bi_skip_dm_default_key = true;\n"
        "}\n\n"
        "static inline bool bio_should_skip_dm_default_key(const struct bio *bio)\n"
        "{\n"
        "\treturn bio->bi_skip_dm_default_key;\n"
        "}\n\n"
        "static inline void bio_clone_skip_dm_default_key(struct bio *dst,\n"
        "\t\t\t\t\t\t const struct bio *src)\n"
        "{\n"
        "\tdst->bi_skip_dm_default_key = src->bi_skip_dm_default_key;\n"
        "}\n\n"
        "bool __blk_crypto_submit_bio(struct bio *bio);\n",
        "dagu_aosp_dm_default_key",
    )
    patch(
        root / "include/linux/blk-crypto.h",
        "static inline int bio_crypt_clone(struct bio *dst, struct bio *src,\n"
        "\t\t\t\t  gfp_t gfp_mask)\n"
        "{\n"
        "\tif (bio_has_crypt_ctx(src))\n"
        "\t\treturn __bio_crypt_clone(dst, src, gfp_mask);\n"
        "\treturn 0;\n"
        "}\n",
        "static inline int bio_crypt_clone(struct bio *dst, struct bio *src,\n"
        "\t\t\t\t  gfp_t gfp_mask)\n"
        "{\n"
        "\tbio_clone_skip_dm_default_key(dst, src);\n"
        "\tif (bio_has_crypt_ctx(src))\n"
        "\t\treturn __bio_crypt_clone(dst, src, gfp_mask);\n"
        "\treturn 0;\n"
        "}\n",
        "bio_clone_skip_dm_default_key(dst, src)",
    )

    # 3. fscrypt helper
    patch(
        root / "include/linux/fscrypt.h",
        "#endif\t/* _LINUX_FSCRYPT_H */\n",
        "/* dagu_aosp_dm_default_key: file contents must not use dm-default-key */\n"
        "#if IS_ENABLED(CONFIG_FS_ENCRYPTION) && IS_ENABLED(CONFIG_DM_DEFAULT_KEY)\n"
        "static inline bool\n"
        "fscrypt_inode_should_skip_dm_default_key(const struct inode *inode)\n"
        "{\n"
        "\treturn IS_ENCRYPTED(inode) && S_ISREG(inode->i_mode);\n"
        "}\n"
        "#else\n"
        "static inline bool\n"
        "fscrypt_inode_should_skip_dm_default_key(const struct inode *inode)\n"
        "{\n"
        "\treturn false;\n"
        "}\n"
        "#endif\n\n"
        "#endif\t/* _LINUX_FSCRYPT_H */\n",
        "dagu_aosp_dm_default_key",
    )

    # 4. fscrypt inline-crypt hooks
    patch(
        root / "fs/crypto/inline_crypt.c",
        "\tconst struct fscrypt_inode_info *ci;\n"
        "\tu64 dun[BLK_CRYPTO_DUN_ARRAY_SIZE];\n\n"
        "\tif (!fscrypt_inode_uses_inline_crypto(inode))\n"
        "\t\treturn;\n",
        "\tconst struct fscrypt_inode_info *ci;\n"
        "\tu64 dun[BLK_CRYPTO_DUN_ARRAY_SIZE];\n\n"
        "\tif (fscrypt_inode_should_skip_dm_default_key(inode))\n"
        "\t\tbio_set_skip_dm_default_key(bio);\n\n"
        "\tif (!fscrypt_inode_uses_inline_crypto(inode))\n"
        "\t\treturn;\n",
        "bio_set_skip_dm_default_key(bio)",
    )
    patch(
        root / "fs/crypto/inline_crypt.c",
        "\tif (!!bc != fscrypt_inode_uses_inline_crypto(inode))\n"
        "\t\treturn false;\n"
        "\tif (!bc)\n"
        "\t\treturn true;\n",
        "\tif (!!bc != fscrypt_inode_uses_inline_crypto(inode))\n"
        "\t\treturn false;\n"
        "\tif (bio_should_skip_dm_default_key(bio) !=\n"
        "\t    fscrypt_inode_should_skip_dm_default_key(inode))\n"
        "\t\treturn false;\n"
        "\tif (!bc)\n"
        "\t\treturn true;\n",
        "bio_should_skip_dm_default_key(bio) !=", 
    )
    patch(
        root / "fs/crypto/inline_crypt.c",
        "\tif (!bh_get_inode_and_lblk_num(next_bh, &inode, &next_lblk))\n"
        "\t\treturn !bio->bi_crypt_context;\n",
        "\tif (!bh_get_inode_and_lblk_num(next_bh, &inode, &next_lblk))\n"
        "\t\treturn !bio->bi_crypt_context &&\n"
        "\t\t       !bio_should_skip_dm_default_key(bio);\n",
        "!bio_should_skip_dm_default_key(bio);",
    )

    # 5. f2fs GC/raw bio hooks
    patch(
        root / "fs/f2fs/data.c",
        "\tif (!fio || !fio->encrypted_page)\n"
        "\t\tfscrypt_set_bio_crypt_ctx(bio, inode, first_idx, gfp_mask);\n"
        "}\n",
        "\tif (!fio || !fio->encrypted_page)\n"
        "\t\tfscrypt_set_bio_crypt_ctx(bio, inode, first_idx, gfp_mask);\n"
        "\telse if (fscrypt_inode_should_skip_dm_default_key(inode))\n"
        "\t\tbio_set_skip_dm_default_key(bio);\n"
        "}\n",
        "else if (fscrypt_inode_should_skip_dm_default_key(inode))",
    )
    patch(
        root / "fs/f2fs/data.c",
        "\tif (fio && fio->encrypted_page)\n"
        "\t\treturn !bio_has_crypt_ctx(bio);\n\n"
        "\treturn fscrypt_mergeable_bio(bio, inode, next_idx);\n",
        "\tif (fio && fio->encrypted_page)\n"
        "\t\treturn !bio_has_crypt_ctx(bio) &&\n"
        "\t\t       (bio_should_skip_dm_default_key(bio) ==\n"
        "\t\t\tfscrypt_inode_should_skip_dm_default_key(inode));\n\n"
        "\treturn fscrypt_mergeable_bio(bio, inode, next_idx);\n",
        "fscrypt_inode_should_skip_dm_default_key(inode));",
    )

    # 6. bounce-clone propagation in the software crypto fallback
    patch(
        root / "block/blk-crypto-fallback.c",
        "\tbio_clone_blkg_association(bio, bio_src);\n\n"
        "\t/*\n"
        "\t * Move page array up in the allocated memory for the bio vecs as far as\n",
        "\tbio_clone_blkg_association(bio, bio_src);\n"
        "\tbio_clone_skip_dm_default_key(bio, bio_src);\n\n"
        "\t/*\n"
        "\t * Move page array up in the allocated memory for the bio vecs as far as\n",
        "bio_clone_skip_dm_default_key(bio, bio_src)",
    )

    # 7. Kconfig + Makefile
    patch(
        root / "drivers/md/Kconfig",
        "config DM_CRYPT\n",
        "config DM_DEFAULT_KEY\n"
        "\ttristate \"Default-key target support\"\n"
        "\tdepends on BLK_DEV_DM\n"
        "\tdepends on BLK_INLINE_ENCRYPTION\n"
        "\tdepends on FS_ENCRYPTION_INLINE_CRYPT\n"
        "\thelp\n"
        "\t  This device-mapper target allows you to create a device that\n"
        "\t  assigns a default encryption key to bios that aren't for an\n"
        "\t  encrypted file's contents.  This is used to implement metadata\n"
        "\t  encryption on Android.\n\n"
        "\t  If unsure, say N.\n\n"
        "config DM_CRYPT\n",
        "config DM_DEFAULT_KEY",
    )
    patch(
        root / "drivers/md/Makefile",
        "obj-$(CONFIG_DM_CRYPT)\t\t+= dm-crypt.o\n",
        "obj-$(CONFIG_DM_CRYPT)\t\t+= dm-crypt.o\n"
        "obj-$(CONFIG_DM_DEFAULT_KEY)\t+= dm-default-key.o\n",
        "dm-default-key.o",
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
