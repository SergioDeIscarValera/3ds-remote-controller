#include "sockets_ctr.h"

#include <3ds.h>

#include <errno.h>
#include <poll.h>
#include <reent.h>
#include <string.h>
#include <sys/iosupport.h>

#define FIRST_DESCRIPTOR 0x4000
#define HANDLE_COUNT 8
#define FILE_SIZE 32
#define POLLED_MOST 4u
#define POLL_COMMAND IPC_MakeHeader(0x14, 2, 4)

int __real___alloc_handle(int device);
__handle *__real___get_handle(int descriptor);
void __real___release_handle(int descriptor);
int __real__close_r(struct _reent *reent, int descriptor);
int __real_poll(struct pollfd *watched, nfds_t count, int timeout);

extern Handle SOCU_handle;

/* As newlib lays them out: libctru's socket takes the file to follow its handle. */
typedef struct {
    __handle handle;
    u32 file[FILE_SIZE / sizeof(u32)];
} open_file;

static struct {
    u32 thread;
    bool used[HANDLE_COUNT];
    open_file files[HANDLE_COUNT];
} sockets;

static u32 this_thread(void)
{
    u32 id = 0;
    svcGetThreadId(&id, CUR_THREAD_HANDLE);
    return id;
}

void ctr_sockets_are_the_probes(bool probes)
{
    sockets.thread = probes ? this_thread() : 0;
}

static int index_of(int descriptor)
{
    int index = descriptor - FIRST_DESCRIPTOR;
    return index >= 0 && index < HANDLE_COUNT ? index : -1;
}

int __wrap___alloc_handle(int device)
{
    if (sockets.thread == 0 || sockets.thread != this_thread() ||
        devoptab_list[device]->structSize > FILE_SIZE)
        return __real___alloc_handle(device);
    for (int index = 0; index < HANDLE_COUNT; index++) {
        if (sockets.used[index])
            continue;
        sockets.used[index] = true;
        open_file *file = &sockets.files[index];
        memset(file, 0, sizeof *file);
        file->handle = (__handle){(unsigned int)device, 1, file->file};
        return FIRST_DESCRIPTOR + index;
    }
    return -1;
}

__handle *__wrap___get_handle(int descriptor)
{
    int index = index_of(descriptor);
    if (index < 0)
        return __real___get_handle(descriptor);
    return sockets.used[index] ? &sockets.files[index].handle : NULL;
}

void __wrap___release_handle(int descriptor)
{
    int index = index_of(descriptor);
    if (index < 0)
        __real___release_handle(descriptor);
    else
        sockets.used[index] = false;
}

int __wrap__close_r(struct _reent *reent, int descriptor)
{
    if (index_of(descriptor) < 0)
        return __real__close_r(reent, descriptor);
    const __handle *handle = __wrap___get_handle(descriptor);
    if (handle == NULL) {
        reent->_errno = EBADF;
        return -1;
    }
    const devoptab_t *device = devoptab_list[handle->device];
    int closed = 0;
    if (device->close_r != NULL) {
        reent->deviceData = device->deviceData;
        closed = device->close_r(reent, handle->fileStruct);
    }
    __wrap___release_handle(descriptor);
    return closed;
}

/* libctru's poll with the descriptors on the stack, where it takes them from the heap. */
int __wrap_poll(struct pollfd *watched, nfds_t count, int timeout)
{
    struct pollfd asked[POLLED_MOST];
    if (count == 0 || count > POLLED_MOST || index_of(watched[0].fd) < 0)
        return __real_poll(watched, count, timeout);
    for (nfds_t index = 0; index < count; index++) {
        const __handle *handle = __wrap___get_handle(watched[index].fd);
        asked[index] = (struct pollfd){.fd = handle == NULL ? -1 : *(int *)handle->fileStruct,
                                       .events = watched[index].events};
    }

    u32 size = count * sizeof asked[0];
    u32 *command = getThreadCommandBuffer();
    u32 *replies = getThreadStaticBuffers();
    u32 before[2] = {replies[0], replies[1]};
    command[0] = POLL_COMMAND;
    command[1] = count;
    command[2] = (u32)timeout;
    command[3] = IPC_Desc_CurProcessId();
    command[5] = IPC_Desc_StaticBuffer(size, 10);
    command[6] = (u32)asked;
    replies[0] = IPC_Desc_StaticBuffer(size, 0);
    replies[1] = (u32)asked;
    Result sent = svcSendSyncRequest(SOCU_handle);
    replies[0] = before[0];
    replies[1] = before[1];
    if (R_FAILED(sent) || R_FAILED((Result)command[1]) || (int)command[2] < 0)
        return -1;

    for (nfds_t index = 0; index < count; index++)
        watched[index].revents = asked[index].revents;
    return (int)command[2];
}
