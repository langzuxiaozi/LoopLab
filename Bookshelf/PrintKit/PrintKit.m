#import "PrintKit.h"
NSString *PrintFolio(NSInteger index) {
    return [NSString stringWithFormat:@"VOL. %02ld", (long)index + 1];
}
