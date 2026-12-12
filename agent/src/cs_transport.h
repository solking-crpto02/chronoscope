/*
 * Chronoscope agent - output transport (stdout pipe or TCP listener).
 * SPDX-License-Identifier: MIT
 */
#ifndef CS_TRANSPORT_H
#define CS_TRANSPORT_H

#include <stddef.h>

typedef struct cs_transport {
    int mode;        /* 0 = stdout, 1 = tcp */
    int listen_fd;
    int client_fd;
    int port;
} cs_transport_t;

int  cs_transport_open_stdout(cs_transport_t *t);
int  cs_transport_open_tcp(cs_transport_t *t, const char *bind_addr, int port);
/* Accept a pending client (tcp). Returns 1 if a new client connected. */
int  cs_transport_poll(cs_transport_t *t);
int  cs_transport_connected(const cs_transport_t *t);
/* Write a whole record. On failure the client is dropped and -1 returned. */
int  cs_transport_write(cs_transport_t *t, const char *buf, size_t len);
void cs_transport_close(cs_transport_t *t);

#endif /* CS_TRANSPORT_H */
