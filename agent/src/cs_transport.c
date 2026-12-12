/*
 * Chronoscope agent - output transport (stdout pipe or TCP listener).
 *
 * stdout mode is meant for   ssh root@target chronoscope-agent --stdout | ...
 * TCP mode serves one analyzer at a time; on QNX 8.0 this uses the io-sock
 * networking stack (link with -lsocket).
 *
 * SPDX-License-Identifier: MIT
 */
#include "cs_transport.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int cs_transport_open_stdout(cs_transport_t *t)
{
    memset(t, 0, sizeof(*t));
    t->mode = 0;
    t->listen_fd = -1;
    t->client_fd = STDOUT_FILENO;
    return 0;
}

int cs_transport_open_tcp(cs_transport_t *t, const char *bind_addr, int port)
{
    memset(t, 0, sizeof(*t));
    t->mode = 1;
    t->client_fd = -1;
    t->port = port;

    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) {
        return -1;
    }
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

    struct sockaddr_in sa;
    memset(&sa, 0, sizeof(sa));
    sa.sin_family = AF_INET;
    sa.sin_port = htons((unsigned short)port);
    if (bind_addr == NULL || inet_pton(AF_INET, bind_addr, &sa.sin_addr) != 1) {
        sa.sin_addr.s_addr = htonl(INADDR_ANY);
    }
    if (bind(fd, (struct sockaddr *)&sa, sizeof(sa)) < 0 || listen(fd, 1) < 0) {
        close(fd);
        return -1;
    }
    int fl = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, fl | O_NONBLOCK);
    t->listen_fd = fd;
    return 0;
}

int cs_transport_poll(cs_transport_t *t)
{
    if (t->mode != 1) {
        return 0;
    }
    struct pollfd p = { .fd = t->listen_fd, .events = POLLIN, .revents = 0 };
    if (poll(&p, 1, 0) <= 0 || !(p.revents & POLLIN)) {
        return 0;
    }
    int c = accept(t->listen_fd, NULL, NULL);
    if (c < 0) {
        return 0;
    }
    if (t->client_fd >= 0) {
        /* one analyzer at a time: the newest connection wins */
        close(t->client_fd);
    }
    int one = 1;
    setsockopt(c, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    t->client_fd = c;
    fprintf(stderr, "chronoscope-agent: analyzer connected\n");
    return 1;
}

int cs_transport_connected(const cs_transport_t *t)
{
    return t->client_fd >= 0;
}

int cs_transport_write(cs_transport_t *t, const char *buf, size_t len)
{
    if (t->client_fd < 0) {
        return -1;
    }
    size_t off = 0;
    while (off < len) {
        ssize_t w = write(t->client_fd, buf + off, len - off);
        if (w < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (t->mode == 1) {
                fprintf(stderr, "chronoscope-agent: analyzer disconnected\n");
                close(t->client_fd);
            }
            t->client_fd = -1;
            return -1;
        }
        off += (size_t)w;
    }
    return 0;
}

void cs_transport_close(cs_transport_t *t)
{
    if (t->mode == 1) {
        if (t->client_fd >= 0) {
            close(t->client_fd);
        }
        if (t->listen_fd >= 0) {
            close(t->listen_fd);
        }
    } else {
        fflush(stdout);
    }
    t->client_fd = -1;
    t->listen_fd = -1;
}
