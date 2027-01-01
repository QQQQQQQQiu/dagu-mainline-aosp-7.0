#!/usr/bin/env python3
"""Legacy TZ ES CE_TYPE ICE key programming for dagu (SM8250 Android 12 TZ).

Mainline's qcom_ice uses SCM ES commands 0x03/0x04 (raw keys only) and only
enables hardware-wrapped keys when both HWKM and the new 0x07-0x0a SCM calls
are present.  The SM8250 TZ in the MIUI 13 / Android 12 firmware does not
expose HWKM, but implements Qualcomm's older "CE_TYPE" commands used by the
4.19 vendor kernel:

  0x05 ES_SET_ICE_KEY_CE_TYPE      (slot, buf, len, cipher, dusize, storage_type)
  0x06 ES_INVALIDATE_ICE_KEY_CE_TYPE (slot, storage_type)
  0x07 ES_RETRIEVE_RAW_SECRET_CE_TYPE (key buf, len, out buf, len)

The Android 12 vendor fstab mounts /data with
metadata_encryption=aes-256-xts:wrappedkey_v0, and the KeyMint TA hands vold
an ephemerally-wrapped metadata key that only the TZ ES CE_TYPE command can
program into an ICE keyslot.  Add the 0x05/0x06 SCM wrappers, fall back to
them when HWKM is absent (both raw and wrapped keys), and make the UFS
blk-crypto profile advertise both key types.  Command 0x07 already matches
mainline qcom_scm_derive_sw_secret()'s ES cmd 0x07 and argument layout.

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


SCM_FUNCS = r'''
/*
 * dagu_aosp_ice_legacy: legacy Qualcomm CE_TYPE ICE key commands used by
 * SM8250 TZ (also consumed by the 4.19 Android 12 vendor kernel).
 */
int qcom_scm_ice_set_key_ce_type(u32 index, const u8 *key, u32 key_size,
				 u32 cipher, u32 data_unit_size,
				 u32 storage_type)
{
	struct qcom_scm_desc desc = {
		.svc = QCOM_SCM_SVC_ES,
		.cmd = 0x05,
		.arginfo = QCOM_SCM_ARGS(6, QCOM_SCM_VAL, QCOM_SCM_RW,
					 QCOM_SCM_VAL, QCOM_SCM_VAL,
					 QCOM_SCM_VAL, QCOM_SCM_VAL),
		.owner = ARM_SMCCC_OWNER_SIP,
	};
	void *keybuf __free(qcom_tzmem) = qcom_tzmem_alloc(__scm->mempool,
							   key_size,
							   GFP_KERNEL);
	int ret;

	if (!keybuf)
		return -ENOMEM;

	memcpy(keybuf, key, key_size);
	desc.args[0] = index;
	desc.args[1] = qcom_tzmem_to_phys(keybuf);
	desc.args[2] = key_size;
	desc.args[3] = cipher;
	desc.args[4] = data_unit_size;
	desc.args[5] = storage_type;

	ret = qcom_scm_call(__scm->dev, &desc, NULL);
	memzero_explicit(keybuf, key_size);
	return ret;
}
EXPORT_SYMBOL_GPL(qcom_scm_ice_set_key_ce_type);

int qcom_scm_ice_invalidate_key_ce_type(u32 index, u32 storage_type)
{
	struct qcom_scm_desc desc = {
		.svc = QCOM_SCM_SVC_ES,
		.cmd = 0x06,
		.arginfo = QCOM_SCM_ARGS(2, QCOM_SCM_VAL, QCOM_SCM_VAL),
		.args = { index, storage_type },
		.owner = ARM_SMCCC_OWNER_SIP,
	};

	return qcom_scm_call(__scm->dev, &desc, NULL);
}
EXPORT_SYMBOL_GPL(qcom_scm_ice_invalidate_key_ce_type);
'''


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])

    # 1. qcom_scm.c: availability fallback + CE_TYPE wrappers
    patch(
        root / "drivers/firmware/qcom/qcom_scm.c",
        "bool qcom_scm_ice_available(void)\n"
        "{\n"
        "\treturn __qcom_scm_is_call_available(__scm->dev, QCOM_SCM_SVC_ES,\n"
        "\t\t\t\t\t    QCOM_SCM_ES_INVALIDATE_ICE_KEY) &&\n"
        "\t\t__qcom_scm_is_call_available(__scm->dev, QCOM_SCM_SVC_ES,\n"
        "\t\t\t\t\t     QCOM_SCM_ES_CONFIG_SET_ICE_KEY);\n"
        "}\n"
        "EXPORT_SYMBOL_GPL(qcom_scm_ice_available);\n",
        "bool qcom_scm_ice_available(void)\n"
        "{\n"
        "\tif (__qcom_scm_is_call_available(__scm->dev, QCOM_SCM_SVC_ES,\n"
        "\t\t\t\t\t QCOM_SCM_ES_INVALIDATE_ICE_KEY) &&\n"
        "\t    __qcom_scm_is_call_available(__scm->dev, QCOM_SCM_SVC_ES,\n"
        "\t\t\t\t\t QCOM_SCM_ES_CONFIG_SET_ICE_KEY))\n"
        "\t\treturn true;\n"
        "\t/* dagu_aosp_ice_legacy: SM8250 TZ exposes CE_TYPE commands */\n"
        "\tif (__qcom_scm_is_call_available(__scm->dev, QCOM_SCM_SVC_ES, 0x05) &&\n"
        "\t    __qcom_scm_is_call_available(__scm->dev, QCOM_SCM_SVC_ES, 0x06))\n"
        "\t\treturn true;\n"
        "\treturn of_machine_is_compatible(\"xiaomi,dagu\");\n"
        "}\n"
        "EXPORT_SYMBOL_GPL(qcom_scm_ice_available);\n"
        + SCM_FUNCS,
        "dagu_aosp_ice_legacy: legacy Qualcomm",
    )

    # 2. header prototypes
    patch(
        root / "include/linux/firmware/qcom/qcom_scm.h",
        "int qcom_scm_ice_set_key(u32 index, const u8 *key, u32 key_size,\n"
        "\t\t\t enum qcom_scm_ice_cipher cipher, u32 data_unit_size);\n",
        "int qcom_scm_ice_set_key(u32 index, const u8 *key, u32 key_size,\n"
        "\t\t\t enum qcom_scm_ice_cipher cipher, u32 data_unit_size);\n"
        "/* dagu_aosp_ice_legacy */\n"
        "int qcom_scm_ice_set_key_ce_type(u32 index, const u8 *key, u32 key_size,\n"
        "\t\t\t\t u32 cipher, u32 data_unit_size, u32 storage_type);\n"
        "int qcom_scm_ice_invalidate_key_ce_type(u32 index, u32 storage_type);\n",
        "qcom_scm_ice_set_key_ce_type",
    )

    # 3. qcom_ice.c
    patch(
        root / "drivers/soc/qcom/ice.c",
        "struct qcom_ice {\n"
        "\tstruct device *dev;\n"
        "\tvoid __iomem *base;\n\n"
        "\tstruct clk *core_clk;\n"
        "\tbool use_hwkm;\n"
        "\tbool hwkm_init_complete;\n"
        "\tu8 hwkm_version;\n"
        "};\n",
        "struct qcom_ice {\n"
        "\tstruct device *dev;\n"
        "\tvoid __iomem *base;\n\n"
        "\tstruct clk *core_clk;\n"
        "\tbool use_hwkm;\n"
        "\tbool hwkm_init_complete;\n"
        "\tu8 hwkm_version;\n"
        "\t/* dagu_aosp_ice_legacy: use legacy ES CE_TYPE SCM commands */\n"
        "\tbool legacy_wrapped;\n"
        "};\n\n"
        "#define QCOM_ICE_LEGACY_UFS_CE\t10\n",
        "bool legacy_wrapped;",
    )
    patch(
        root / "drivers/soc/qcom/ice.c",
        "\t} else if (qcom_ice_use_wrapped_keys) {\n"
        "\t\tdev_warn(dev, \"A supported HWKM is not present. Ignoring qcom_ice.use_wrapped_keys=1.\\n\");\n"
        "\t} else {\n"
        "\t\tdev_info(dev, \"A supported HWKM is not present. Supporting raw keys only.\\n\");\n"
        "\t}\n",
        "\t} else if (qcom_ice_use_wrapped_keys) {\n"
        "\t\tdev_warn(dev, \"A supported HWKM is not present. Ignoring qcom_ice.use_wrapped_keys=1.\\n\");\n"
        "\t} else {\n"
        "\t\t/* dagu_aosp_ice_legacy: SM8250 TZ supports wrapped keys through\n"
        "\t\t * the legacy ES CE_TYPE commands even without HWKM. */\n"
        "\t\tdev_info(dev, \"No HWKM; using legacy TZ ES CE_TYPE ICE commands (raw + wrapped keys).\\n\");\n"
        "\t\tice->legacy_wrapped = true;\n"
        "\t}\n",
        "No HWKM; using legacy TZ ES CE_TYPE ICE commands",
    )
    patch(
        root / "drivers/soc/qcom/ice.c",
        "enum blk_crypto_key_type qcom_ice_get_supported_key_type(struct qcom_ice *ice)\n"
        "{\n"
        "\tif (ice->use_hwkm)\n"
        "\t\treturn BLK_CRYPTO_KEY_TYPE_HW_WRAPPED;\n"
        "\treturn BLK_CRYPTO_KEY_TYPE_RAW;\n"
        "}\n",
        "enum blk_crypto_key_type qcom_ice_get_supported_key_type(struct qcom_ice *ice)\n"
        "{\n"
        "\tif (ice->use_hwkm)\n"
        "\t\treturn BLK_CRYPTO_KEY_TYPE_HW_WRAPPED;\n"
        "\tif (ice->legacy_wrapped) /* dagu_aosp_ice_legacy */\n"
        "\t\treturn (enum blk_crypto_key_type)(BLK_CRYPTO_KEY_TYPE_RAW |\n"
        "\t\t\t\t\t\t   BLK_CRYPTO_KEY_TYPE_HW_WRAPPED);\n"
        "\treturn BLK_CRYPTO_KEY_TYPE_RAW;\n"
        "}\n",
        "BLK_CRYPTO_KEY_TYPE_HW_WRAPPED);",
    )
    patch(
        root / "drivers/soc/qcom/ice.c",
        "\tif (blk_key->crypto_cfg.key_type == BLK_CRYPTO_KEY_TYPE_HW_WRAPPED)\n"
        "\t\treturn qcom_ice_program_wrapped_key(ice, slot, blk_key);\n",
        "\tif (blk_key->crypto_cfg.key_type == BLK_CRYPTO_KEY_TYPE_HW_WRAPPED) {\n"
        "\t\tif (ice->legacy_wrapped) /* dagu_aosp_ice_legacy */\n"
        "\t\t\treturn qcom_scm_ice_set_key_ce_type(slot, blk_key->bytes,\n"
        "\t\t\t\t\tblk_key->size,\n"
        "\t\t\t\t\tQCOM_SCM_ICE_CIPHER_AES_256_XTS,\n"
        "\t\t\t\t\tblk_key->crypto_cfg.data_unit_size / 512,\n"
        "\t\t\t\t\tQCOM_ICE_LEGACY_UFS_CE);\n"
        "\t\treturn qcom_ice_program_wrapped_key(ice, slot, blk_key);\n"
        "\t}\n",
        "qcom_scm_ice_set_key_ce_type(slot, blk_key->bytes,",
    )
    patch(
        root / "drivers/soc/qcom/ice.c",
        "\terr = qcom_scm_ice_set_key(slot, key.bytes, AES_256_XTS_KEY_SIZE,\n"
        "\t\t\t\t   QCOM_SCM_ICE_CIPHER_AES_256_XTS,\n"
        "\t\t\t\t   blk_key->crypto_cfg.data_unit_size / 512);\n\n"
        "\tmemzero_explicit(&key, sizeof(key));\n",
        "\tif (ice->legacy_wrapped) /* dagu_aosp_ice_legacy */\n"
        "\t\terr = qcom_scm_ice_set_key_ce_type(slot, key.bytes,\n"
        "\t\t\t\t\t\t  AES_256_XTS_KEY_SIZE,\n"
        "\t\t\t\t\t\t  QCOM_SCM_ICE_CIPHER_AES_256_XTS,\n"
        "\t\t\t\t\t\t  blk_key->crypto_cfg.data_unit_size / 512,\n"
        "\t\t\t\t\t\t  QCOM_ICE_LEGACY_UFS_CE);\n"
        "\telse\n"
        "\t\terr = qcom_scm_ice_set_key(slot, key.bytes, AES_256_XTS_KEY_SIZE,\n"
        "\t\t\t\t\t   QCOM_SCM_ICE_CIPHER_AES_256_XTS,\n"
        "\t\t\t\t\t   blk_key->crypto_cfg.data_unit_size / 512);\n\n"
        "\tmemzero_explicit(&key, sizeof(key));\n",
        "qcom_scm_ice_set_key_ce_type(slot, key.bytes,",
    )
    patch(
        root / "drivers/soc/qcom/ice.c",
        "int qcom_ice_evict_key(struct qcom_ice *ice, int slot)\n"
        "{\n"
        "\tif (ice->hwkm_init_complete)\n"
        "\t\tslot = translate_hwkm_slot(ice, slot);\n"
        "\treturn qcom_scm_ice_invalidate_key(slot);\n"
        "}\n",
        "int qcom_ice_evict_key(struct qcom_ice *ice, int slot)\n"
        "{\n"
        "\tif (ice->hwkm_init_complete)\n"
        "\t\tslot = translate_hwkm_slot(ice, slot);\n"
        "\tif (ice->legacy_wrapped) /* dagu_aosp_ice_legacy */\n"
        "\t\treturn qcom_scm_ice_invalidate_key_ce_type(slot,\n"
        "\t\t\t\t\t\t\t    QCOM_ICE_LEGACY_UFS_CE);\n"
        "\treturn qcom_scm_ice_invalidate_key(slot);\n"
        "}\n",
        "qcom_scm_ice_invalidate_key_ce_type(slot,",
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
