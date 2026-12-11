/* This translation unit intentionally includes only the DTF public header. */
#include "dualtopofill.h"

#include <stdlib.h>

int main(void)
{
    const dtf_point points[] = {{0.0, 0.0}, {2.0, 0.0}, {2.0, 2.0}, {0.0, 2.0}};
    const dtf_polygon polygon = {1u, DTF_NO_PARENT, DTF_OPERATION_PAINT, 7u, points, 4u};
    size_t workspace_bytes = 0;
    size_t workspace_alignment = 0;
    dtf_error error;

    if (dtf_workspace_size(1u, 4u, 3u, &workspace_bytes, &workspace_alignment) != DTF_STATUS_OK ||
        workspace_bytes == 0u || workspace_alignment == 0u)
    {
        return EXIT_FAILURE;
    }

    void *workspace = malloc(workspace_bytes);
    if (workspace == NULL)
    {
        return EXIT_FAILURE;
    }

    const dtf_status status = dtf_validate(&polygon, 1u, 3u, 3u,
                                          workspace, workspace_bytes, &error);
    free(workspace);
    return status == DTF_STATUS_OK ? EXIT_SUCCESS : EXIT_FAILURE;
}
