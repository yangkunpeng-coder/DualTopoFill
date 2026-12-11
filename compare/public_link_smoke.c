#include "dualtopofill.h"
#include <stdlib.h>
#include <stdio.h>

int main(void)
{
    const dtf_point points[] = {{0,0},{2,0},{2,2},{0,2}};
    const dtf_polygon polygon = {1,DTF_NO_PARENT,DTF_OPERATION_PAINT,7,points,4};
    size_t bytes, alignment;
    uint32_t pixels[9];
    dtf_raster output = {pixels,3,3,3,0};
    if (dtf_workspace_size(1,4,3,&bytes,&alignment) != DTF_STATUS_OK)
        return EXIT_FAILURE;
    void *memory = malloc(bytes);
    int result = EXIT_FAILURE;
    if (memory != NULL &&
        dtf_rasterize(&polygon,1,&output,memory,bytes,NULL) == DTF_STATUS_OK)
    {
        const uint32_t expected[] = {7,7,0,7,7,0,0,0,0};
        result = EXIT_SUCCESS;
        for (size_t i = 0; i < 9; ++i)
            if (pixels[i] != expected[i]) result = EXIT_FAILURE;
    }
    free(memory);
    if (result == EXIT_SUCCESS) puts("DTF static public API PASS");
    return result;
}
