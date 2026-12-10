// mrctl - MediaRemote control shim.
//
// macOS 15.4+ gates MediaRemote behind Apple's platform signature, so an ordinary
// process gets a silent no-op. /usr/bin/perl is signed com.apple.perl and has no
// library validation, so it will load this dylib and the call inherits that identity.
//
//   clang -dynamiclib -framework Foundation -o mrctl.dylib mrctl.m
//   MR_CMD=pause MR_COUNT=3 /usr/bin/perl -e 'use DynaLoader; DynaLoader::dl_load_file("mrctl.dylib",0)'
//
// macOS has ONE "now playing" slot; the slot hands off after each command, so N
// sends walk through N playing apps. Hence MR_COUNT.
#import <Foundation/Foundation.h>
#include <dlfcn.h>

typedef Boolean (*SendCmdFn)(uint32_t, CFDictionaryRef);

__attribute__((constructor))
static void run(void) {
    void *h = dlopen("/System/Library/PrivateFrameworks/MediaRemote.framework/MediaRemote", RTLD_NOW);
    if (!h) { fprintf(stderr, "mrctl: dlopen failed\n"); return; }
    SendCmdFn send = (SendCmdFn)dlsym(h, "MRMediaRemoteSendCommand");
    if (!send) { fprintf(stderr, "mrctl: symbol missing\n"); return; }

    const char *cmd = getenv("MR_CMD");
    const char *cnt = getenv("MR_COUNT");
    uint32_t code = (cmd && strcmp(cmd, "play") == 0) ? 0 : 1;   // 0=Play 1=Pause
    int n = cnt ? atoi(cnt) : 1;
    if (n < 1) n = 1;
    if (n > 8) n = 8;                                            // sanity cap

    // MRMediaRemoteSendCommand is ASYNCHRONOUS - it dispatches an XPC message and
    // returns immediately. Exiting the process right after the call kills it before
    // delivery, so the command silently does nothing. Always settle after a send.
    for (int i = 0; i < n; i++) {
        send(code, NULL);
        usleep(250000);                                          // deliver, and let the slot hand off
    }
    printf("mrctl: sent %s x%d\n", code == 0 ? "play" : "pause", n);
    fflush(stdout);
}
