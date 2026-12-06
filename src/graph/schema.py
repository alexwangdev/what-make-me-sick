"""Graph model (spec section 3): 12 node types, 15 edge types (v2.1 adds SUBSTITUTES)."""

NODE_TYPES = {
    "Person": "id",
    "Meal": "id",
    "FoodItem": "name",
    "Ingredient": "name",
    "SymptomEpisode": "id",
    "Symptom": "name",
    "Medication": "name",
    "Confounder": "id",
    "InteractionRule": "id",
    "EliminationPlan": "id",
    "Digest": "id",
    "Product": "barcode",
}

# edge -> (from labels, to labels)
EDGE_TYPES = {
    "ATE": ("Person", "Meal"),
    "INCLUDES": ("Meal", "FoodItem"),
    "HAS_INGREDIENT": ("FoodItem", "Ingredient"),
    "SAME_AS_PRODUCT": ("FoodItem", "Product"),
    "EXPERIENCED": ("Person", "SymptomEpisode"),
    "OF_TYPE": ("SymptomEpisode", "Symptom"),
    "TOOK": ("Person", "Medication"),
    "LOGGED": ("Person", "Confounder"),
    "INTERACTS_WITH": ("Ingredient", "Medication"),
    "SUSPECT_FOR": ("Ingredient|FoodItem", "SymptomEpisode"),
    "CO_SUSPECT": ("Ingredient", "Symptom"),
    "CO_OCCURS": ("Symptom", "Symptom"),
    "TARGETS": ("EliminationPlan", "Ingredient"),
    "SUMMARIZES": ("Digest", "Ingredient|Symptom"),
    "SUBSTITUTES": ("Ingredient", "Ingredient"),  # v2.1: curated / user swap ideas {note, source}
}

# Computed edges: produced by scoring runs, bulk-deletable, never user-entered.
# INTERACTS_WITH is materialized from InteractionRule nodes + diary overlaps, so it is
# recomputed alongside them.
COMPUTED_EDGES = ("SUSPECT_FOR", "CO_SUSPECT", "CO_OCCURS", "INTERACTS_WITH")
RAW_EDGES = tuple(e for e in EDGE_TYPES if e not in COMPUTED_EDGES)
