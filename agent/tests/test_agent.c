/*
 * Unit tests for the platform-neutral parts of chronoscope-agent.
 * Built and run on a Linux host by `make test`.
 * SPDX-License-Identifier: MIT
 */
#include "cs_json.h"
#include "cs_platform.h"
#include "cs_probe.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static int g_fail = 0;
static int g_pass = 0;

#define CHECK(cond) do { \
    if (cond) { g_pass++; } \
    else { g_fail++; fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); } \
} while (0)

static void test_json_basic(void)
{
    cs_json_t j;
    cs_json_init(&j);
    cs_json_obj_begin(&j);
    cs_json_kv_str(&j, "type", "hello");
    cs_json_kv_i64(&j, "n", -42);
    cs_json_kv_u64(&j, "big", 18446744073709551615ull);
    cs_json_key(&j, "arr");
    cs_json_arr_begin(&j);
    cs_json_i64(&j, 1);
    cs_json_i64(&j, 2);
    cs_json_arr_begin(&j);
    cs_json_str(&j, "x");
    cs_json_arr_end(&j);
    cs_json_arr_end(&j);
    cs_json_key(&j, "ok");
    cs_json_bool(&j, 1);
    cs_json_key(&j, "none");
    cs_json_null(&j);
    cs_json_obj_end(&j);
    CHECK(strcmp(j.buf, "{\"type\":\"hello\",\"n\":-42,\"big\":18446744073709551615,"
                        "\"arr\":[1,2,[\"x\"]],\"ok\":true,\"none\":null}") == 0);
    CHECK(j.depth == 0);
    cs_json_free(&j);
}

static void test_json_escape(void)
{
    cs_json_t j;
    cs_json_init(&j);
    cs_json_str(&j, "a\"b\\c\nd\x01");
    CHECK(strcmp(j.buf, "\"a\\\"b\\\\c\\nd\\u0001\"") == 0);
    cs_json_free(&j);
}

static void test_json_raw_and_reset(void)
{
    cs_json_t j;
    cs_json_init(&j);
    cs_json_obj_begin(&j);
    cs_json_key(&j, "th");
    cs_json_raw(&j, "[[1,2]]", 7);
    cs_json_kv_i64(&j, "after", 3);
    cs_json_obj_end(&j);
    CHECK(strcmp(j.buf, "{\"th\":[[1,2]],\"after\":3}") == 0);
    cs_json_reset(&j);
    cs_json_arr_begin(&j);
    cs_json_arr_end(&j);
    CHECK(strcmp(j.buf, "[]") == 0);
    cs_json_free(&j);
}

static void test_json_grows(void)
{
    cs_json_t j;
    cs_json_init(&j);
    cs_json_arr_begin(&j);
    for (int i = 0; i < 100000; i++) {
        cs_json_i64(&j, i);
    }
    cs_json_arr_end(&j);
    CHECK(!j.oom);
    CHECK(j.len > 100000);
    CHECK(j.buf[0] == '[' && j.buf[j.len - 1] == ']');
    cs_json_free(&j);
}

static void test_ring(void)
{
    cs_lat_ring_t r;
    uint32_t out[16];
    uint64_t missed = 0, dropped = 0;
    CHECK(cs_lat_ring_init(&r, 4) == 0);
    cs_lat_ring_push(&r, 10, 0);
    cs_lat_ring_push(&r, 20, 1);
    size_t n = cs_lat_ring_drain(&r, out, 16, &missed, &dropped);
    CHECK(n == 2 && out[0] == 10 && out[1] == 20);
    CHECK(missed == 1 && dropped == 0);

    /* overflow keeps the newest samples and counts drops */
    for (int i = 1; i <= 6; i++) {
        cs_lat_ring_push(&r, (uint64_t)i, 0);
    }
    n = cs_lat_ring_drain(&r, out, 16, &missed, &dropped);
    CHECK(n == 4 && out[0] == 3 && out[3] == 6);
    CHECK(dropped == 2 && missed == 0);

    /* saturation */
    cs_lat_ring_push(&r, 1ull << 40, 0);
    n = cs_lat_ring_drain(&r, out, 16, NULL, NULL);
    CHECK(n == 1 && out[0] == UINT32_MAX);

    /* partial drain */
    for (int i = 0; i < 3; i++) {
        cs_lat_ring_push(&r, 100u + (uint64_t)i, 0);
    }
    n = cs_lat_ring_drain(&r, out, 2, NULL, NULL);
    CHECK(n == 2 && out[0] == 100 && out[1] == 101);
    n = cs_lat_ring_drain(&r, out, 2, NULL, NULL);
    CHECK(n == 1 && out[0] == 102);
    cs_lat_ring_destroy(&r);
}

static void test_next_deadline(void)
{
    uint64_t missed = 99;
    /* on time */
    CHECK(cs_probe_next_deadline(1000, 1010, 1000, &missed) == 2000 && missed == 0);
    /* early wake (should not happen, but must not underflow) */
    CHECK(cs_probe_next_deadline(1000, 900, 1000, &missed) == 2000 && missed == 0);
    /* 2.5 periods late: two deadlines were skipped entirely */
    CHECK(cs_probe_next_deadline(1000, 3500, 1000, &missed) == 4000 && missed == 2);
    /* exactly one period late */
    CHECK(cs_probe_next_deadline(1000, 2000, 1000, &missed) == 3000 && missed == 1);
}

static int g_seen_self = 0;
static void count_cb(const cs_thread_t *t, void *ctx)
{
    int *n = ctx;
    (*n)++;
    if (t->pid == getpid()) {
        g_seen_self = 1;
    }
}

static void test_platform(void)
{
    cs_sysinfo_t si;
    CHECK(cs_plat_init(&si) == 0);
    CHECK(si.ncpu >= 1);
    uint64_t a = cs_now_ns();
    uint64_t b = cs_now_ns();
    CHECK(b >= a);
    int n = 0;
    CHECK(cs_plat_snapshot(count_cb, &n, getpid()) >= 1);
    CHECK(g_seen_self);
    uint64_t idle[256];
    CHECK(cs_plat_cpu_idle(idle, 256) >= 1);

    cs_ptimer_t *t = cs_ptimer_create();
    CHECK(t != NULL);
    uint64_t dl = cs_now_ns() + 2000000ull;
    CHECK(cs_ptimer_wait_until(t, dl) == 0);
    CHECK(cs_now_ns() >= dl);
    cs_ptimer_destroy(t);
}

static void test_probe_runs(void)
{
    cs_probe_t p;
    cs_probe_cfg_t cfg = { 500000ull, 10, 0, 0 }; /* 0.5 ms */
    CHECK(cs_probe_start(&p, &cfg) == 0);
    struct timespec ts = { 0, 60 * 1000000L };
    nanosleep(&ts, NULL);
    uint32_t out[4096];
    size_t n = cs_lat_ring_drain(&p.ring, out, 4096, NULL, NULL);
    cs_probe_stop(&p);
    CHECK(p.started_ok);
    CHECK(n >= 20); /* ~120 expected; generous for loaded CI machines */
}

int main(void)
{
    test_json_basic();
    test_json_escape();
    test_json_raw_and_reset();
    test_json_grows();
    test_ring();
    test_next_deadline();
    test_platform();
    test_probe_runs();
    printf("agent unit tests: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
