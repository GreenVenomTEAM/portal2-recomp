// Rendu Direct3D 9 natif sur iOS (P2_RENDERER=d3d9, runtime/d3d9.c) : ce que
// l'app iOS fait autour de libd3d9metal, liée statiquement (tools/build_ios.py
// --d3d9metal).
// - Au lancement (ios/main_ios.c) : appareil Metal capable (textures BC, que
//   Source utilise partout et que mtld3d crée sans solution de repli), sinon
//   retour à OpenGL ; cache des nuanceurs dans Library/Caches ; cadence
//   plafonnée comme en OpenGL (P2_IOS_MAX_FPS, 60 par défaut, et économie
//   d'énergie : power_ios.m).
// - À la création de la vue Metal (runtime/sdl_video.c) : échelle de rendu de
//   l'app (P2_IOS_RENDER_SCALE) au lieu de l'échelle native que SDL donne à la
//   couche, pour que mtld3d (taille du drawable = bounds × contentsScale)
//   présente une image de la taille du tampon arrière du jeu, sans
//   rééchantillonnage ; fréquence d'affichage demandée comme en OpenGL.
// - À chaque Present : compteur d'images (rt_ios_frames), lu par le compteur
//   affiché et par les tapes au dos (clic tenu au moins deux images) ; la
//   cadence P2_FRAME_LOG est comptée par runtime/d3d9.c lui-même.
#include <TargetConditionals.h>
#if TARGET_OS_IPHONE
#import <Metal/Metal.h>
#import <UIKit/UIKit.h>
#include <math.h>
#include <mach/mach.h>
#include <mach/task_info.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "d3d9_bridge.h"
#include "metal_ios.h"
#include "power_ios.h"
#include "settings.h"

extern _Atomic unsigned long rt_ios_frames;   // gl_ios.m
float rt_ios_render_scale(void);                    // sdl_ios.m
void rt_ios_view_set_scale(void *uiview, float wanted); // sdl_ios.m
void rt_ios_request_frame_rate(void);  // gl_ios.m

int rt_renderer_request(const char *value);   // runtime/d3d9.c
_Atomic int rt_ios_metal_active;   // une image présentée par Direct3D 9 (compteur : « METAL »)
static id<MTLDevice> rt_ios_metal_device;
static _Atomic unsigned long rt_ios_memory_warning_frame;
static void presented(void) {
    unsigned long frame = ++rt_ios_frames;
    rt_ios_metal_active = 1;
    // Check whether managed-resource eviction after the last memory warning
    // actually returned Metal memory once queued GPU work had time to retire.
    unsigned long warning_frame = atomic_load_explicit(&rt_ios_memory_warning_frame, memory_order_acquire);
    if (warning_frame && frame == warning_frame + 30) {
        if (rt_ios_metal_device) {
            fprintf(stderr, "[ios] Metal memory after managed eviction: %.1f MiB allocated\n",
                    (double)rt_ios_metal_device.currentAllocatedSize / (1024.0 * 1024.0));
        }
        atomic_store_explicit(&rt_ios_memory_warning_frame, 0, memory_order_release);
    }
    // Sample Metal's live allocation periodically; never log every frame.
    if (rt_ios_metal_device && frame % 300 == 0) {
        unsigned long long used = (unsigned long long)rt_ios_metal_device.currentAllocatedSize;
        unsigned long long budget = (unsigned long long)rt_ios_metal_device.recommendedMaxWorkingSetSize;
        fprintf(stderr, "[ios] Metal memory: %.1f / %.1f MiB allocated (%.0f%% of recommended working set)\n",
                (double)used / (1024.0 * 1024.0),
                (double)budget / (1024.0 * 1024.0),
                budget ? (double)used * 100.0 / (double)budget : 0.0);
    }
}
static void metal_memory_warning(NSNotification *notification) {
    (void)notification;
    if (rt_ios_metal_device) {
        unsigned long long used = (unsigned long long)rt_ios_metal_device.currentAllocatedSize;
        unsigned long long budget = (unsigned long long)rt_ios_metal_device.recommendedMaxWorkingSetSize;
        fprintf(stderr, "[ios] Metal memory warning: %.1f / %.1f MiB allocated\n",
                (double)used / (1024.0 * 1024.0),
                (double)budget / (1024.0 * 1024.0));
    } else {
        fprintf(stderr, "[ios] Metal memory warning received\n");
    }

    task_vm_info_data_t vm = {0};
    mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    kern_return_t result = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vm, &count);
    if (result == KERN_SUCCESS) {
        fprintf(stderr,
                "[ios] process memory at warning: phys_footprint %.1f MiB, resident %.1f MiB, internal %.1f MiB, compressed %.1f MiB\n",
                (double)vm.phys_footprint / (1024.0 * 1024.0),
                (double)vm.resident_size / (1024.0 * 1024.0),
                (double)vm.internal / (1024.0 * 1024.0),
                (double)vm.compressed / (1024.0 * 1024.0));
    } else {
        fprintf(stderr, "[ios] process memory query failed: kern_return=%d\n", result);
    }

    // UIKit may call this on its main thread while the guest is rendering.
    // Ask the D3D9 bridge to evict managed textures at the next safe Present.
    atomic_store_explicit(&rt_ios_memory_warning_frame,
                          atomic_load_explicit(&rt_ios_frames, memory_order_acquire),
                          memory_order_release);
    extern void rt_d3d9_memory_warning(void);
    rt_d3d9_memory_warning();
}
// libd3d9metal.a n'est liée dans l'exécutable qu'avec tools/build_ios.py
// --d3d9metal, qui définit alors RT_D3D9METAL_STATIC pour ce fichier (et pour
// runtime/d3d9.c). Sans elle, annoncer Metal ferait retomber src/main.c sur
// OpenGL avec un message trompeur.
#ifdef RT_D3D9METAL_STATIC
static int d3d9metal_linked(void) { return 1; }
#else
static int d3d9metal_linked(void) { return 0; }
#endif

int rt_ios_metal_usable(char *why, size_t size) {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) { snprintf(why, size, "no Metal device"); return 0; }
    rt_ios_metal_device = device;
    // The iOS mtld3d build decodes BC1/BC2/BC3 blocks in its Metal upload
    // pass when the GPU has no native BC texture support (e.g. Apple A16).
    const char *bc_mode = device.supportsBCTextureCompression
        ? "hardware BC textures"
        : "software BC1/2/3 Metal decode";
    snprintf(why, size, "%s, %s, %.0f MiB recommended working set", device.name.UTF8String,
             bc_mode, (double)device.recommendedMaxWorkingSetSize / (1024.0 * 1024.0));
    return 1;
}

// Clés MTLD3D_CONFIG propres à iOS, devant celles de l'utilisateur (la
// dernière gagne ; runtime/d3d9.c ajoute ensuite ses plafonds mémoire devant).
// present.maxFps : lu une fois par mtld3d à son initialisation (sa config est
// figée ensuite), d'où l'économie d'énergie appliquée au lancement seulement.
// render.scale (réglage « Upscaling (MetalFX) », P2_IOS_UPSCALE) : la scène est
// rendue à cette fraction du tampon arrière du jeu, lui-même à l'échelle de
// Résolution (P2_IOS_RENDER_SCALE), puis agrandie par MetalFX ; l'écran étire
// ensuite le tampon arrière jusqu'à sa taille native.
void rt_ios_metal_config(char *out, size_t size) {
    double scale;
    rt_ios_metal_keys(out, size, rt_ios_max_fps(), getenv("P2_IOS_UPSCALE"), &scale);
    if (scale < 1) fprintf(stderr, "[ios] MetalFX : rendu à %.0f %% du tampon arrière, agrandi par MetalFX\n", scale * 100);
}
// Réglage d'agrandissement MetalFX sans rendu Metal : sans effet, dit une fois.
static void upscale_ignored(void) {
    double scale;
    char keys[96];
    rt_ios_metal_keys(keys, sizeof(keys), 60, getenv("P2_IOS_UPSCALE"), &scale);
    if (scale < 1) fprintf(stderr, "[ios] MetalFX : agrandissement %g ignoré (rendu OpenGL)\n", scale);
}

int rt_ios_metal_prepare(void) {
    // Metal par défaut ; le réglage ou P2_RENDERER=opengl gardent OpenGL.
    if (rt_renderer_request(getenv("P2_RENDERER")) < 0) { upscale_ignored(); return 0; }
    char why[256];
    if (!d3d9metal_linked()) {
        fprintf(stderr, "[ios] renderer: libd3d9metal not linked in (build without --d3d9metal), staying on OpenGL\n");
        setenv("P2_RENDERER", "opengl", 1);
        upscale_ignored();
        return 0;
    }
    if (!rt_ios_metal_usable(why, sizeof(why))) {
        fprintf(stderr, "[ios] renderer: Metal unusable (%s), staying on OpenGL\n", why);
        setenv("P2_RENDERER", "opengl", 1);   // src/main.c ne tente alors pas libd3d9metal
        upscale_ignored();
        return 0;
    }
    setenv("P2_RENDERER", "d3d9", 1);
    fprintf(stderr, "[ios] renderer: Metal (%s)\n", why);
    [[NSNotificationCenter defaultCenter] addObserverForName:UIApplicationDidReceiveMemoryWarningNotification
                                                        object:nil
                                                         queue:nil
                                                    usingBlock:^(NSNotification *note) {
        metal_memory_warning(note);
    }];
    const char *home = getenv("HOME");
    if (!getenv("P2_D3D9_CACHE") && home) {
        char cache[1024];
        snprintf(cache, sizeof(cache), "%s/Library/Caches/d3d9metal", home);
        setenv("P2_D3D9_CACHE", cache, 0);   // runtime/d3d9.c crée le dossier
    }
    char ours[128];
    rt_ios_metal_config(ours, sizeof(ours));
    const char *given = getenv("MTLD3D_CONFIG");
    if (!given || !*given) setenv("MTLD3D_CONFIG", ours, 1);
    else {
        size_t length = strlen(ours) + 1 + strlen(given) + 1;
        char *joined = malloc(length);
        if (joined) {
            snprintf(joined, length, "%s;%s", ours, given);
            setenv("MTLD3D_CONFIG", joined, 1);
            free(joined);
        }
    }
    rt_d3d9_on_present = presented;
    return 1;
}

void rt_ios_metal_view_created(void *metal_view) {
    UIView *view = (__bridge UIView *)metal_view;
    // SDL : échelle native de l'écran si la fenêtre est haute résolution, 1 sinon.
    rt_ios_view_set_scale(metal_view, rt_ios_render_scale());
    CAMetalLayer *layer = (CAMetalLayer *)view.layer;
    fprintf(stderr, "[ios] Metal view: %.0fx%.0f points, scale %.2f, drawable %.0fx%.0f\n", view.bounds.size.width,
            view.bounds.size.height, layer.contentsScale, layer.drawableSize.width, layer.drawableSize.height);
    rt_ios_request_frame_rate();
}
#endif
