# Story 1.1 spike: kernel boot arguments for the isolated RT cores (RK3588: cores 5-7 are three of the four Cortex-A76).
# NOT validated on hardware until REPORT.md holds a measured run. A later image reuses this file unchanged with
# `require <path>/bootargs.inc`: it is a hard assignment, so it overrides the `?=` placeholder in velora-bootargs.inc.
# Only RT arguments belong here; root device, console and ro/rw are the image's own business.
VELORA_BOOTARGS_RT = "isolcpus=managed_irq,domain,5-7 nohz_full=5-7 rcu_nocbs=5-7 irqaffinity=0-4 threadirqs cpufreq.default_governor=performance"
