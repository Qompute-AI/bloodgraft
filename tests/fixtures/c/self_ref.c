/* A linked-list node refers to itself through a pointer field. */
#include <stdint.h>

struct node { int32_t v; struct node *next; };
typedef struct tree { struct tree *kids[2]; int32_t v; } tree_t;

int32_t head_value(const struct node *n) { return n->v; }

int32_t local_node(int32_t v) {
    struct node n = { v, 0 };
    return n.v + 1;
}

int32_t local_tree(int32_t v) {
    tree_t t = { { 0, 0 }, v };
    return t.v;
}

int32_t plain(int32_t v) { return v * 2; }
