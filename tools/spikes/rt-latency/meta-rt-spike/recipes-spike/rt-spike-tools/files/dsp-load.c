/*
 * dsp-load: synthetic audio render load for the Story 1.1 latency spike.
 *
 * One SCHED_FIFO thread pinned to each given core wakes every period (default 1333333 ns, 64 frames at 48 kHz) and
 * runs floating point filter work over a private buffer until the busy share of that period (default 70 %) has elapsed.
 * Its priority stays below cyclictest and rtla timerlat, so their wakeups preempt it.
 *
 * Statistics are rewritten to the -s file every few seconds and on exit; "state=done" is written only on a clean stop.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define NSEC 1000000000LL
#define MAX_THREADS 16
#define BUF_SAMPLES 32768 /* 128 KiB per core: exceeds L1, exercises L2 */
#define CHUNK 256

static volatile sig_atomic_t stop;

struct worker {
	pthread_t thread;
	int cpu;
	unsigned long long periods;
	unsigned long long overruns;
	long long cpu_ns;
	long long wall_ns;
	float sink;
	float buf[BUF_SAMPLES];
};

static long long period_ns = 1333333;
static int busy_pct = 70;

static void on_signal(int sig)
{
	(void)sig;
	stop = 1;
}

static long long now_ns(clockid_t clk)
{
	struct timespec ts;

	clock_gettime(clk, &ts);
	return (long long)ts.tv_sec * NSEC + ts.tv_nsec;
}

static float render_chunk(float *buf, unsigned int *pos, float state)
{
	unsigned int i, p = *pos;
	float z1 = state, z2 = 0.0f;

	for (i = 0; i < CHUNK; i++) {
		float in = buf[p];
		float out = 0.2f * in + z1;

		z1 = 0.4f * in + 0.5f * out + z2;
		z2 = 0.2f * in - 0.25f * out + 1e-9f;
		buf[p] = out * 0.5f + 0.25f;
		p = (p + 17) % BUF_SAMPLES;
	}
	*pos = p;
	return z1;
}

static void *run(void *arg)
{
	struct worker *w = arg;
	long long busy_ns = period_ns * busy_pct / 100;
	long long release, start_wall, start_cpu;
	unsigned int pos = 0;
	float state = 0.0f;

	memset(w->buf, 0, sizeof(w->buf));
	start_wall = now_ns(CLOCK_MONOTONIC);
	start_cpu = now_ns(CLOCK_THREAD_CPUTIME_ID);
	release = start_wall + period_ns;

	while (!stop) {
		struct timespec ts = { .tv_sec = release / NSEC, .tv_nsec = release % NSEC };
		long long end = release + busy_ns, t;

		while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR && !stop)
			;
		do {
			state = render_chunk(w->buf, &pos, state);
		} while (now_ns(CLOCK_MONOTONIC) < end);

		t = now_ns(CLOCK_MONOTONIC);
		release += period_ns;
		if (t > release) { /* the period was missed: count it and resynchronise, never run back to back */
			long long missed = (t - release) / period_ns + 1;

			__atomic_add_fetch(&w->overruns, (unsigned long long)missed, __ATOMIC_RELAXED);
			release += missed * period_ns;
		}
		__atomic_add_fetch(&w->periods, 1, __ATOMIC_RELAXED);
		__atomic_store_n(&w->cpu_ns, now_ns(CLOCK_THREAD_CPUTIME_ID) - start_cpu, __ATOMIC_RELAXED);
		__atomic_store_n(&w->wall_ns, t - start_wall, __ATOMIC_RELAXED);
	}
	w->sink = state;
	return NULL;
}

static int write_stats(const char *path, struct worker *w, int n, const char *state)
{
	char tmp[4096];
	FILE *f = stdout;
	int i;

	if (path) {
		snprintf(tmp, sizeof(tmp), "%s.tmp", path);
		f = fopen(tmp, "w");
		if (!f)
			return -1;
	}
	fprintf(f, "state=%s period_ns=%lld busy_target_pct=%d\n", state, period_ns, busy_pct);
	for (i = 0; i < n; i++) {
		long long cpu = __atomic_load_n(&w[i].cpu_ns, __ATOMIC_RELAXED);
		long long wall = __atomic_load_n(&w[i].wall_ns, __ATOMIC_RELAXED);

		fprintf(f, "cpu=%d periods=%llu overruns=%llu busy_pct=%.2f elapsed_s=%.1f\n", w[i].cpu,
			__atomic_load_n(&w[i].periods, __ATOMIC_RELAXED),
			__atomic_load_n(&w[i].overruns, __ATOMIC_RELAXED),
			wall > 0 ? 100.0 * (double)cpu / (double)wall : 0.0, (double)wall / NSEC);
	}
	if (!path)
		return fflush(f);
	if (fclose(f) != 0)
		return -1;
	return rename(tmp, path);
}

/* "5-7", "5,6,7" or a mix */
static int parse_cpus(const char *s, struct worker *w)
{
	int n = 0;

	while (*s) {
		char *end;
		long a = strtol(s, &end, 10), b;

		if (end == s || a < 0)
			return -1;
		b = a;
		if (*end == '-') {
			s = end + 1;
			b = strtol(s, &end, 10);
			if (end == s || b < a)
				return -1;
		}
		for (; a <= b; a++) {
			if (n >= MAX_THREADS || a >= CPU_SETSIZE)
				return -1;
			w[n++].cpu = (int)a;
		}
		if (*end == ',')
			end++;
		else if (*end)
			return -1;
		s = end;
	}
	return n;
}

static void usage(void)
{
	fprintf(stderr, "usage: dsp-load [-c cpus=5-7] [-p period_ns=1333333] [-b busy_pct=70] [-P fifo_prio=70]\n"
			"                [-s stats_file] [-i stats_interval_s=10] [-d duration_s=0 (until SIGTERM/SIGINT)]\n");
	exit(2);
}

int main(int argc, char **argv)
{
	static struct worker workers[MAX_THREADS];
	const char *cpus = "5-7", *stats = NULL;
	int prio = 70, interval = 10, duration = 0, n, i, opt, rc = 0;
	struct sigaction sa;
	sigset_t block, old;
	long long start, last;

	while ((opt = getopt(argc, argv, "c:p:b:P:s:i:d:")) != -1) {
		switch (opt) {
		case 'c': cpus = optarg; break;
		case 'p': period_ns = atoll(optarg); break;
		case 'b': busy_pct = atoi(optarg); break;
		case 'P': prio = atoi(optarg); break;
		case 's': stats = optarg; break;
		case 'i': interval = atoi(optarg); break;
		case 'd': duration = atoi(optarg); break;
		default: usage();
		}
	}
	n = parse_cpus(cpus, workers);
	if (n <= 0 || period_ns < 100000 || period_ns >= NSEC || busy_pct < 1 || busy_pct > 90 || prio < 1 ||
	    prio > 99 || interval < 1 || duration < 0)
		usage();

	if (mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
		perror("dsp-load: mlockall");
		return 1;
	}

	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_signal;
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	/* workers inherit a blocked mask: signals are delivered to the main thread only */
	sigemptyset(&block);
	sigaddset(&block, SIGINT);
	sigaddset(&block, SIGTERM);
	pthread_sigmask(SIG_BLOCK, &block, &old);

	for (i = 0; i < n; i++) {
		struct sched_param sp = { .sched_priority = prio };
		pthread_attr_t attr;
		cpu_set_t set;
		int err;

		CPU_ZERO(&set);
		CPU_SET(workers[i].cpu, &set);
		pthread_attr_init(&attr);
		pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
		pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
		pthread_attr_setschedparam(&attr, &sp);
		pthread_attr_setaffinity_np(&attr, sizeof(set), &set);
		pthread_attr_setstacksize(&attr, 256 * 1024);
		err = pthread_create(&workers[i].thread, &attr, run, &workers[i]);
		pthread_attr_destroy(&attr);
		if (err) {
			fprintf(stderr, "dsp-load: cannot start SCHED_FIFO %d thread on cpu %d: %s\n", prio,
				workers[i].cpu, strerror(err));
			return 1;
		}
	}
	pthread_sigmask(SIG_SETMASK, &old, NULL);

	start = last = now_ns(CLOCK_MONOTONIC);
	while (!stop) {
		struct timespec nap = { .tv_sec = 0, .tv_nsec = 200000000 };
		long long t;

		nanosleep(&nap, NULL);
		t = now_ns(CLOCK_MONOTONIC);
		if (duration && t - start >= (long long)duration * NSEC)
			stop = 1;
		if (!stop && stats && t - last >= (long long)interval * NSEC) {
			if (write_stats(stats, workers, n, "running") != 0) {
				perror("dsp-load: writing stats");
				rc = 1;
				stop = 1;
			}
			last = t;
		}
	}
	for (i = 0; i < n; i++)
		pthread_join(workers[i].thread, NULL);
	if (write_stats(stats, workers, n, rc ? "failed" : "done") != 0) {
		perror("dsp-load: writing stats");
		rc = 1;
	}
	return rc;
}
