#import "TidePrice.h"
NSString *TidePriceString(NSUInteger cents) {
    return [NSString stringWithFormat:@"¥%lu.%02lu", (unsigned long)(cents / 100), (unsigned long)(cents % 100)];
}
