#!/usr/bin/env python3
"""Restore the legacy UFS_IOCTL_QUERY (0x5388) scsi host ioctl for lab librpmb.

Qualcomm's vendor librpmb (used by vendor.qseecomd for RPMB init) opens the
UFS LUN's /dev/sgN node and issues ioctl(fd, UFS_IOCTL_QUERY, buf) with a
`struct ufs_ioctl_query_data` argument.  The downstream 4.19 kernel routed
that through scsi_ioctl() -> scsi_host_template.ioctl -> ufshcd_ioctl() ->
ufshcd_query_ioctl().  Mainline dropped the ufshcd ioctl callback, so the
call now falls through to -EINVAL and qseecomd dies at startup with:

    rpmb_ufs: Error requesting ufs device info via query ioctl (errno 22)
    DrmLibRpmb: Error: rpmb_init failed! with ret = -2
    QSEECOMD: ERROR: RPMB_INIT failed, shall not start listener services

Re-add the 4.19 ufshcd_query_ioctl/ufshcd_ioctl pair on top of the existing
mainline ufshcd_query_{desc,attr,flag} helpers and hook it into
ufshcd_driver_template.ioctl.  Only the read queries used by librpmb are
needed, but the whole 4.19 surface is kept for compatibility.

Idempotent.
"""
from __future__ import annotations

import sys
from pathlib import Path

MARKER = "dagu_ufshcd_ioctl_compat"

UACCESS_ANCHOR = "#include <linux/unaligned.h>\n"
UACCESS_LINE = "#include <linux/uaccess.h>\n"

TEMPLATE_ANCHOR = "static const struct scsi_host_template ufshcd_driver_template = {\n"

EH_ANCHOR = "\t.eh_timed_out\t\t= ufshcd_eh_timed_out,\n"
EH_LINE = "\t.ioctl\t\t\t= ufshcd_ioctl,\n"

CODE = r'''
/* dagu_ufshcd_ioctl_compat: begin */
/*
 * Legacy Qualcomm UFS query ioctl ABI used by vendor librpmb / qseecomd.
 * Layout matches 4.19 include/uapi/scsi/ufs/ioctl.h (8 bytes header followed
 * by an inline data buffer in the same user allocation).
 */
#ifndef UFS_IOCTL_QUERY
#define UFS_IOCTL_QUERY			0x5388
#endif
#ifndef QUERY_ATTR_IDN_BOOT_LU_EN_MAX
#define QUERY_ATTR_IDN_BOOT_LU_EN_MAX	0x02
#endif

struct ufs_ioctl_query_data {
	__u32 opcode;
	__u8 idn;
	__u16 buf_size;
	__u8 buffer[];
};

static int ufshcd_query_ioctl(struct ufs_hba *hba, u8 lun, void __user *buffer)
{
	struct ufs_ioctl_query_data *ioctl_data;
	int err = 0;
	int length = 0;
	void *data_ptr;
	bool flag;
	u32 att;
	u8 index;
	u8 *desc = NULL;

	ioctl_data = kzalloc(sizeof(struct ufs_ioctl_query_data), GFP_KERNEL);
	if (!ioctl_data) {
		err = -ENOMEM;
		goto out;
	}

	/* extract params from user buffer */
	err = copy_from_user(ioctl_data, buffer,
			sizeof(struct ufs_ioctl_query_data));
	if (err) {
		dev_err(hba->dev,
			"%s: Failed copying buffer from user, err %d\n",
			__func__, err);
		goto out_release_mem;
	}

	/* verify legal parameters & send query */
	switch (ioctl_data->opcode) {
	case UPIU_QUERY_OPCODE_READ_DESC:
		switch (ioctl_data->idn) {
		case QUERY_DESC_IDN_DEVICE:
		case QUERY_DESC_IDN_CONFIGURATION:
		case QUERY_DESC_IDN_INTERCONNECT:
		case QUERY_DESC_IDN_GEOMETRY:
		case QUERY_DESC_IDN_POWER:
			index = 0;
			break;
		case QUERY_DESC_IDN_UNIT:
			if (!ufs_is_valid_unit_desc_lun(&hba->dev_info, lun)) {
				dev_err(hba->dev,
					"%s: No unit descriptor for lun 0x%x\n",
					__func__, lun);
				err = -EINVAL;
				goto out_release_mem;
			}
			index = lun;
			break;
		default:
			goto out_einval;
		}
		length = min_t(int, QUERY_DESC_MAX_SIZE,
				ioctl_data->buf_size);
		desc = kzalloc(length, GFP_KERNEL);
		if (!desc) {
			dev_err(hba->dev, "%s: Failed allocating %d bytes\n",
					__func__, length);
			err = -ENOMEM;
			goto out_release_mem;
		}
		err = ufshcd_query_descriptor_retry(hba, ioctl_data->opcode,
				ioctl_data->idn, index, 0, desc, &length);
		break;
	case UPIU_QUERY_OPCODE_READ_ATTR:
		switch (ioctl_data->idn) {
		case QUERY_ATTR_IDN_BOOT_LU_EN:
		case QUERY_ATTR_IDN_POWER_MODE:
		case QUERY_ATTR_IDN_ACTIVE_ICC_LVL:
		case QUERY_ATTR_IDN_OOO_DATA_EN:
		case QUERY_ATTR_IDN_BKOPS_STATUS:
		case QUERY_ATTR_IDN_PURGE_STATUS:
		case QUERY_ATTR_IDN_MAX_DATA_IN:
		case QUERY_ATTR_IDN_MAX_DATA_OUT:
		case QUERY_ATTR_IDN_REF_CLK_FREQ:
		case QUERY_ATTR_IDN_CONF_DESC_LOCK:
		case QUERY_ATTR_IDN_MAX_NUM_OF_RTT:
		case QUERY_ATTR_IDN_EE_CONTROL:
		case QUERY_ATTR_IDN_EE_STATUS:
		case QUERY_ATTR_IDN_SECONDS_PASSED:
			index = 0;
			break;
		case QUERY_ATTR_IDN_DYN_CAP_NEEDED:
		case QUERY_ATTR_IDN_CORR_PRG_BLK_NUM:
			index = lun;
			break;
		default:
			goto out_einval;
		}
		err = ufshcd_query_attr(hba, ioctl_data->opcode,
					ioctl_data->idn, index, 0, &att);
		break;

	case UPIU_QUERY_OPCODE_WRITE_ATTR:
		err = copy_from_user(&att,
				buffer + sizeof(struct ufs_ioctl_query_data),
				sizeof(u32));
		if (err) {
			dev_err(hba->dev,
				"%s: Failed copying buffer from user, err %d\n",
				__func__, err);
			goto out_release_mem;
		}

		switch (ioctl_data->idn) {
		case QUERY_ATTR_IDN_BOOT_LU_EN:
			index = 0;
			if (!att || att > QUERY_ATTR_IDN_BOOT_LU_EN_MAX) {
				dev_err(hba->dev,
					"%s: Illegal ufs query ioctl data, opcode 0x%x, idn 0x%x, att 0x%x\n",
					__func__, ioctl_data->opcode,
					(unsigned int)ioctl_data->idn, att);
				err = -EINVAL;
				goto out_release_mem;
			}
			break;
		default:
			goto out_einval;
		}
		err = ufshcd_query_attr(hba, ioctl_data->opcode,
					ioctl_data->idn, index, 0, &att);
		break;

	case UPIU_QUERY_OPCODE_READ_FLAG:
		switch (ioctl_data->idn) {
		case QUERY_FLAG_IDN_FDEVICEINIT:
		case QUERY_FLAG_IDN_PERMANENT_WPE:
		case QUERY_FLAG_IDN_PWR_ON_WPE:
		case QUERY_FLAG_IDN_BKOPS_EN:
		case QUERY_FLAG_IDN_PURGE_ENABLE:
		case QUERY_FLAG_IDN_FPHYRESOURCEREMOVAL:
		case QUERY_FLAG_IDN_BUSY_RTC:
			break;
		default:
			goto out_einval;
		}
		err = ufshcd_query_flag_retry(hba, ioctl_data->opcode,
			ioctl_data->idn, 0, &flag);
		break;
	default:
		goto out_einval;
	}

	if (err) {
		dev_err(hba->dev, "%s: Query for idn %d failed\n", __func__,
				ioctl_data->idn);
		goto out_release_mem;
	}

	/*
	 * copy response data
	 * As we might end up reading less data then what is specified in
	 * "ioctl_data->buf_size". So we are updating "ioctl_data->
	 * buf_size" to what exactly we have read.
	 */
	switch (ioctl_data->opcode) {
	case UPIU_QUERY_OPCODE_READ_DESC:
		ioctl_data->buf_size = min_t(int, ioctl_data->buf_size, length);
		data_ptr = desc;
		break;
	case UPIU_QUERY_OPCODE_READ_ATTR:
		ioctl_data->buf_size = sizeof(u32);
		data_ptr = &att;
		break;
	case UPIU_QUERY_OPCODE_READ_FLAG:
		ioctl_data->buf_size = 1;
		data_ptr = &flag;
		break;
	case UPIU_QUERY_OPCODE_WRITE_ATTR:
		goto out_release_mem;
	default:
		goto out_einval;
	}

	/* copy to user */
	err = copy_to_user(buffer, ioctl_data,
			sizeof(struct ufs_ioctl_query_data));
	if (err)
		dev_err(hba->dev, "%s: Failed copying back to user.\n",
			__func__);
	err = copy_to_user(buffer + sizeof(struct ufs_ioctl_query_data),
			data_ptr, ioctl_data->buf_size);
	if (err)
		dev_err(hba->dev, "%s: err %d copying back to user.\n",
				__func__, err);
	goto out_release_mem;

out_einval:
	dev_err(hba->dev,
		"%s: illegal ufs query ioctl data, opcode 0x%x, idn 0x%x\n",
		__func__, ioctl_data->opcode, (unsigned int)ioctl_data->idn);
	err = -EINVAL;
out_release_mem:
	kfree(ioctl_data);
	kfree(desc);
out:
	return err;
}

/**
 * ufshcd_ioctl - ufs ioctl callback registered in scsi_host
 * @dev: scsi device required for per LUN queries
 * @cmd: command opcode
 * @buffer: user space buffer for transferring data
 *
 * Supported commands:
 * UFS_IOCTL_QUERY
 */
static int ufshcd_ioctl(struct scsi_device *dev, unsigned int cmd,
			void __user *buffer)
{
	struct ufs_hba *hba = shost_priv(dev->host);
	int err = 0;

	BUG_ON(!hba);

	switch (cmd) {
	case UFS_IOCTL_QUERY:
		if (!buffer) {
			dev_err(hba->dev, "%s: User buffer is NULL!\n",
				 __func__);
			return -EINVAL;
		}
		pm_runtime_get_sync(hba->dev);
		err = ufshcd_query_ioctl(hba, ufshcd_scsi_to_upiu_lun(dev->lun),
				buffer);
		pm_runtime_put_sync(hba->dev);
		break;
	default:
		err = -ENOIOCTLCMD;
		dev_dbg(hba->dev, "%s: Unsupported ioctl cmd %d\n", __func__,
			cmd);
		break;
	}

	return err;
}
/* dagu_ufshcd_ioctl_compat: end */

'''


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    p = Path(sys.argv[1]) / "drivers/ufs/core/ufshcd.c"
    if not p.is_file():
        raise SystemExit(f"error: missing {p}")
    text = p.read_text(encoding="utf-8")
    if MARKER in text:
        print("ufshcd.c: legacy UFS_IOCTL_QUERY already present")
        return 0
    if text.count(UACCESS_ANCHOR) != 1:
        raise SystemExit(
            f"error: {p}: uaccess include anchor not unique "
            f"({text.count(UACCESS_ANCHOR)})"
        )
    if text.count(TEMPLATE_ANCHOR) != 1:
        raise SystemExit(
            f"error: {p}: ufshcd_driver_template anchor not unique "
            f"({text.count(TEMPLATE_ANCHOR)})"
        )
    if text.count(EH_ANCHOR) != 1:
        raise SystemExit(
            f"error: {p}: eh_timed_out anchor not unique "
            f"({text.count(EH_ANCHOR)})"
        )
    text = text.replace(UACCESS_ANCHOR, UACCESS_ANCHOR + UACCESS_LINE, 1)
    text = text.replace(TEMPLATE_ANCHOR, CODE + TEMPLATE_ANCHOR, 1)
    text = text.replace(EH_ANCHOR, EH_ANCHOR + EH_LINE, 1)
    p.write_bytes(text.encode("utf-8"))
    print("ufshcd.c: added legacy UFS_IOCTL_QUERY handler and .ioctl hook")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
