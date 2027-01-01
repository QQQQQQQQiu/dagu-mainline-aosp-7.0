// SPDX-License-Identifier: GPL-2.0-only
/*
 * HyperOS ABL leaves the KPSS watchdog armed. The platform driver
 * probes too late (after the leftover ~6s bite) and ABL returns to
 * fastboot. Pet and stretch the timer before device_initcall.
 *
 * SM8250: watchdog@17c10000, compatible qcom,kpss-wdt, 32764 Hz sleep_clk.
 *
 * Do not poke TLMM/MDSS from here: those ioremaps can hang before PID1
 * while the Logo stays frozen (QHEE). WDT only.
 */
#include <linux/init.h>
#include <linux/io.h>
#include <linux/jiffies.h>
#include <linux/sizes.h>
#include <linux/timer.h>

#define DAGU_KPSS_WDT		0x17c10000
#define WDT_RST			0x04
#define WDT_EN			0x08
#define WDT_BARK_TIME		0x10
#define WDT_BITE_TIME		0x14
#define SLEEP_HZ		32764
/* BITE_TIME is 20 bits (0xfffff), so anything past 32 s wraps to a short bite. */
#define BITE_SEC		30

/*
 * dagu-aosp: ABL leaves the KPSS WDT armed with a short bite and the mainline
 * qcom_wdt + Android init handover is not reliable yet (a 30 s bite reset the
 * device while Android init was still settling).  Keep the early mapping around
 * and pet WDT_RST from a timer so bring-up can run longer than one bite.
 * Remove this timer once the /dev/watchdog handover works.
 */
#define DAGU_WDT_PING_SEC	10

static void __iomem *dagu_wdt_base;
static struct timer_list dagu_wdt_timer;

static void dagu_wdt_ping(struct timer_list *t)
{
	if (dagu_wdt_base)
		writel(1, dagu_wdt_base + WDT_RST);
	mod_timer(&dagu_wdt_timer, jiffies + HZ * DAGU_WDT_PING_SEC);
}

static int __init dagu_kick_abl_wdt(void)
{
	void __iomem *base = ioremap(DAGU_KPSS_WDT, SZ_4K);
	u32 ticks;

	if (!base)
		return 0;

	ticks = SLEEP_HZ * BITE_SEC;
	writel(0, base + WDT_EN);
	writel(1, base + WDT_RST);
	writel(ticks - SLEEP_HZ, base + WDT_BARK_TIME);
	writel(ticks, base + WDT_BITE_TIME);
	writel(1, base + WDT_RST);
	/* Leave armed; the timer below keeps it fed during bring-up. */
	writel(1, base + WDT_EN);

	dagu_wdt_base = base;
	timer_setup(&dagu_wdt_timer, dagu_wdt_ping, 0);
	mod_timer(&dagu_wdt_timer, jiffies + HZ * DAGU_WDT_PING_SEC);
	return 0;
}
early_initcall(dagu_kick_abl_wdt);
