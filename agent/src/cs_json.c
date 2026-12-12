/*
 * Chronoscope agent - minimal streaming JSON writer.
 * SPDX-License-Identifier: MIT
 */
#include "cs_json.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void reserve(cs_json_t *j, size_t extra)
{
    if (j->oom || j->len + extra + 1 <= j->cap) {
        return;
    }
    size_t ncap = j->cap ? j->cap : 1024;
    while (ncap < j->len + extra + 1) {
        ncap *= 2;
    }
    char *nb = realloc(j->buf, ncap);
    if (nb == NULL) {
        j->oom = 1;
        return;
    }
    j->buf = nb;
    j->cap = ncap;
}

static void put(cs_json_t *j, const char *s, size_t n)
{
    reserve(j, n);
    if (j->oom) {
        return;
    }
    memcpy(j->buf + j->len, s, n);
    j->len += n;
    j->buf[j->len] = '\0';
}

static void putc_(cs_json_t *j, char c)
{
    put(j, &c, 1);
}

/* Emit a separating comma if this is not the first value at this depth. */
static void value_prefix(cs_json_t *j)
{
    if (j->after_key) {
        j->after_key = 0;
        return;
    }
    if (j->depth > 0) {
        if (j->need_comma[j->depth]) {
            putc_(j, ',');
        }
        j->need_comma[j->depth] = 1;
    }
}

void cs_json_init(cs_json_t *j)
{
    memset(j, 0, sizeof(*j));
}

void cs_json_free(cs_json_t *j)
{
    free(j->buf);
    memset(j, 0, sizeof(*j));
}

void cs_json_reset(cs_json_t *j)
{
    j->len = 0;
    j->depth = 0;
    j->after_key = 0;
    j->oom = 0;
    memset(j->need_comma, 0, sizeof(j->need_comma));
    if (j->buf) {
        j->buf[0] = '\0';
    }
}

static void open_(cs_json_t *j, char c)
{
    value_prefix(j);
    putc_(j, c);
    if (j->depth + 1 < CS_JSON_MAX_DEPTH) {
        j->depth++;
        j->need_comma[j->depth] = 0;
    } else {
        j->oom = 1; /* nesting too deep: mark output invalid */
    }
}

static void close_(cs_json_t *j, char c)
{
    putc_(j, c);
    if (j->depth > 0) {
        j->depth--;
    }
}

void cs_json_obj_begin(cs_json_t *j) { open_(j, '{'); }
void cs_json_obj_end(cs_json_t *j) { close_(j, '}'); }
void cs_json_arr_begin(cs_json_t *j) { open_(j, '['); }
void cs_json_arr_end(cs_json_t *j) { close_(j, ']'); }

static void put_escaped(cs_json_t *j, const char *s)
{
    putc_(j, '"');
    for (const unsigned char *p = (const unsigned char *)(s ? s : ""); *p; p++) {
        switch (*p) {
        case '"':  put(j, "\\\"", 2); break;
        case '\\': put(j, "\\\\", 2); break;
        case '\n': put(j, "\\n", 2); break;
        case '\r': put(j, "\\r", 2); break;
        case '\t': put(j, "\\t", 2); break;
        case '\b': put(j, "\\b", 2); break;
        case '\f': put(j, "\\f", 2); break;
        default:
            if (*p < 0x20) {
                char tmp[8];
                int n = snprintf(tmp, sizeof(tmp), "\\u%04x", *p);
                put(j, tmp, (size_t)n);
            } else {
                putc_(j, (char)*p);
            }
        }
    }
    putc_(j, '"');
}

void cs_json_key(cs_json_t *j, const char *key)
{
    value_prefix(j);
    put_escaped(j, key);
    putc_(j, ':');
    j->after_key = 1;
}

void cs_json_str(cs_json_t *j, const char *s)
{
    value_prefix(j);
    put_escaped(j, s);
}

void cs_json_i64(cs_json_t *j, int64_t v)
{
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "%" PRId64, v);
    value_prefix(j);
    put(j, tmp, (size_t)n);
}

void cs_json_u64(cs_json_t *j, uint64_t v)
{
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "%" PRIu64, v);
    value_prefix(j);
    put(j, tmp, (size_t)n);
}

void cs_json_bool(cs_json_t *j, int v)
{
    value_prefix(j);
    if (v) {
        put(j, "true", 4);
    } else {
        put(j, "false", 5);
    }
}

void cs_json_null(cs_json_t *j)
{
    value_prefix(j);
    put(j, "null", 4);
}

void cs_json_raw(cs_json_t *j, const char *json, size_t len)
{
    value_prefix(j);
    put(j, json, len);
}

void cs_json_kv_str(cs_json_t *j, const char *k, const char *v)
{
    cs_json_key(j, k);
    cs_json_str(j, v);
}

void cs_json_kv_i64(cs_json_t *j, const char *k, int64_t v)
{
    cs_json_key(j, k);
    cs_json_i64(j, v);
}

void cs_json_kv_u64(cs_json_t *j, const char *k, uint64_t v)
{
    cs_json_key(j, k);
    cs_json_u64(j, v);
}

void cs_json_newline(cs_json_t *j)
{
    putc_(j, '\n');
}
