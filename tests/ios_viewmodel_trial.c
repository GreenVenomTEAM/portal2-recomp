// Standalone fixture, no game files needed. Build from the repository root:
// cc -Ulinux -Wno-attributes -DRT_FAST_MEMORY -Iruntime tests/ios_viewmodel_trial.c -o trial
#include <assert.h>
#include <stdlib.h>
#include "ios/portal2_viewmodel.h"

uint8_t *M;
enum { BASE = 0x10000, PLAYER = 0x1500000, GUN = 0x1510000, VIEW = 0x1520000,
       PH = (2<<16)|1, GH = (3<<16)|685, VH = (4<<16)|686 };
static const GuestModule mod = {.name="server.so", .base=BASE};
static int calls, fail_create;
static const char *map = "maps/sp_a3_speed_ramp.bsp";
static P2ViewTrial trial;
static CPU cpu;

const GuestModule *rt_find_module(const char *name) { return !strcmp(name,mod.name) ? &mod : NULL; }
static void dummy(CPU *c) { (void)c; }
gfn rt_lookup(uint32_t address) { return address > BASE ? dummy : NULL; }
int rt_guest_readable(uint32_t address) { return address < 0x1530000; }

static void entity(uint32_t handle, uint32_t obj, uint32_t type) {
    uint32_t entry = BASE + P2_LIST + 24*(handle & 0xffff);
    W32(entry + 4, obj);
    W32(entry + 8, handle >> 16);
    W32(obj, BASE + type);
    W32(obj + P2_REF, handle);
}

static void create_view(void) {
    entity(VH,VIEW,P2_VM);
    W32(PLAYER + P2_VIEW, VH);
    W32(VIEW + P2_VM_OWNER, PH);
}

uint32_t rt_invoke(CPU *c, uint32_t address, const uint32_t *args, size_t count) {
    assert(c == &cpu);
    calls++;
    switch (address - BASE) {
    case P2_CREATE_VM:
        assert(count == 2 && args[0] == PLAYER && !args[1]);
        if (!fail_create) create_view();
        break;
    case P2_BIND_VM:
        assert(count == 1 && args[0] == GUN && R32(PLAYER + P2_VIEW) == VH);
        W32(VIEW + P2_VM_WEAPON, GH);
        W16(VIEW + P2_MODEL, 55);
        break;
    case P2_SHOW_VM:
        assert(count == 2 && args[0] == GUN && args[1] == 1 && R32(VIEW + P2_VM_WEAPON) == GH);
        W32(VIEW + P2_EFFECTS, 0);
        break;
    default: assert(0);
    }
    return 0;
}

static void reset(void) {
    trial = (P2ViewTrial){0};
    calls = fail_create = 0;
    memset(M+PLAYER,0,0x30000);
    entity(PH,PLAYER,P2_PLAYER);
    entity(GH,GUN,P2_GUN);
    W32(PLAYER + P2_ACTIVE,GH);
    W32(PLAYER + P2_CAMERA,UINT32_MAX);
    W32(PLAYER + P2_VIEW,UINT32_MAX);
    W8(PLAYER + P2_DRAW,1);
    W32(GUN + P2_OWNER,PH);
}

static int fire(int client_view) {
    p2_poll_view(&trial,&cpu,1000,map,0,685,client_view);
    assert(!calls);
    WF(GUN + P2_SECONDARY,10.25f);
    p2_poll_view(&trial,&cpu,1600,map,0,685,client_view);
    return calls;
}

int main(void) {
    M = calloc(1,0x1530000);
    assert(M);
    const unsigned char id[20] = {0x37,0xb7,0x57,0x91,0x97,0x88,0x28,0xe1,0xf0,0x3f,
        0x27,0xe1,0x20,0x48,0xe4,0x82,0x69,0x68,0xd0,0x53};
    memcpy(GPTR(BASE+0x184), id, sizeof(id));
    W32(BASE+P2_LIST_PTR,BASE+P2_LIST);
    W32(BASE+P2_PLAYER+0x568,BASE+P2_CREATE_VM);
    W32(BASE+P2_GUN+0x400,BASE+P2_BIND_VM);
    W32(BASE+P2_GUN+0x434,BASE+P2_SHOW_VM);
    assert(p2_trial_map(map) && p2_trial_map("maps/sp_a4_intro.bsp"));
    assert(!p2_trial_map("maps/sp_a3_01.bsp") && !p2_trial_map("maps/mp_coop_lobby_3.bsp"));
    reset(); assert(fire(0)==3);
    WF(GUN+P2_PRIMARY,15);
    p2_poll_view(&trial,&cpu,2500,map,0,685,0);
    assert(calls==3);
    reset(); create_view(); assert(fire(0)==2);
    reset(); create_view(); W32(VIEW+P2_VM_WEAPON,GH); W16(VIEW+P2_MODEL,55); assert(fire(1)==0);
    reset(); create_view(); W32(VIEW+P2_EFFECTS,P2_NODRAW); assert(fire(1)==2);
    reset(); create_view(); W32(VIEW+P2_VM_OWNER,7); assert(!fire(0));
    reset(); W32(PLAYER+P2_VIEW,VH-(1<<16)); assert(fire(0)==3);
    reset(); W32(PLAYER+P2_VIEW,GH); assert(!fire(0));
    reset(); W8(PLAYER+P2_DRAW,0); assert(!fire(0));
    reset(); W8(PLAYER+P2_LIFE,1); assert(!fire(0));
    reset(); W32(PLAYER+P2_CAMERA,8); assert(!fire(0));
    reset(); W8(PLAYER+P2_HOLDING,1); assert(!fire(0));
    reset(); W32(GUN+P2_OWNER,3); assert(!fire(0));
    reset(); W32(PLAYER+P2_ACTIVE,GH+(1<<16)); assert(!fire(0));
    reset(); fail_create=1; assert(fire(0)==1);
    reset(); assert(!fire(1));
    reset(); W8(BASE+0x184,0); assert(!fire(0));
    free(M);
    puts("Viewmodel recovery fixture passed");
}
