/*
 * Chronoscope agent - minimal streaming JSON writer.
 *
 * The agent emits newline-delimited JSON (NDJSON). This writer appends into a
 * growable buffer, handles string escaping, and inserts commas automatically.
 * No allocation happens on the probe's real-time path; only the sampler
 * thread uses it.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef CS_JSON_H
#define CS_JSON_H

#include <stddef.h>
#include <stdint.h>

#define CS_JSON_MAX_DEPTH 16

typedef struct cs_json {
    char  *buf;
    size_t len;
    size_t cap;
    int    depth;
    int    need_comma[CS_JSON_MAX_DEPTH];
    int    after_key;
    int    oom;      /* set if an allocation failed; output is then invalid */
} cs_json_t;

void cs_json_init(cs_json_t *j);
void cs_json_free(cs_json_t *j);
void cs_json_reset(cs_json_t *j);

void cs_json_obj_begin(cs_json_t *j);
void cs_json_obj_end(cs_json_t *j);
void cs_json_arr_begin(cs_json_t *j);
void cs_json_arr_end(cs_json_t *j);

void cs_json_key(cs_json_t *j, const char *key);
void cs_json_str(cs_json_t *j, const char *s);
void cs_json_i64(cs_json_t *j, int64_t v);
void cs_json_u64(cs_json_t *j, uint64_t v);
void cs_json_bool(cs_json_t *j, int v);
void cs_json_null(cs_json_t *j);
/* Insert an already-encoded JSON value (e.g. an array built separately). */
void cs_json_raw(cs_json_t *j, const char *json, size_t len);

/* Convenience: "key": value pairs. */
void cs_json_kv_str(cs_json_t *j, const char *k, const char *v);
void cs_json_kv_i64(cs_json_t *j, const char *k, int64_t v);
void cs_json_kv_u64(cs_json_t *j, const char *k, uint64_t v);

/* Terminate the current record with '\n'. */
void cs_json_newline(cs_json_t *j);

#endif /* CS_JSON_H */
