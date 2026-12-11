#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TIGER — Build geometry-qualified TIGER/Line performance dataset.

Policy:
- Accept root/strictly-covered/equal-parent-child records.
- Reject invalid or non-covered nodes, and cascade rejection to descendants.
- Reject both members of any sibling conflict pair and their descendants.
- Collapse only exact topological equality on direct parent-child edges.
- Preserve every original administrative identity in identity_mapping.csv.
- Export one canonical geometry per accepted spatial node to GeoPackage.

This script does not assign PAINT/HOLE or class priority. TIGER hierarchy
is a geometry-qualified forest candidate; semantic operation mapping is a
separate, explicit benchmark protocol decision.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
import traceback
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

FILES = {
    "county": "tl_2026_us_county.zip",
    "tract": "tl_2026_06_tract.zip",
    "bg": "tl_2026_06_bg.zip",
    "block": "tl_2026_06_tabblock20.zip",
}
LEVELS = ("county", "tract", "bg", "block")
ACCEPT_STATUSES = {"valid", "strictly_covered", "equal_parent_child"}
REP_STATUSES = {"valid", "strictly_covered"}
REJECT_STATUSES = {"not_covered", "invalid_geometry", "empty_geometry",
                   "null_geometry", "invalid_parent", "missing_parent_geometry",
                   "missing_parent", "duplicate_id", "missing_geoid"}


def log(message: str, path: Path | None = None):
    line = f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    if path:
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def sha256_file(path: Path, chunk_size=8 * 1024 * 1024):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def vsi_zip(path: Path):
    return "/vsizip/" + path.resolve().as_posix()


def read_csv(path: Path):
    import pandas as pd
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def write_csv(df, path: Path):
    df.to_csv(path, index=False, encoding="utf-8-sig", lineterminator="\n")


def validate_and_build_plan(mapping, sibling_pairs):
    """
    Pure table-level stage: classify accepted/rejected source identities,
    collapse exact parent-child equalities, cascade rejections, and validate
    the resulting directed forest.
    """
    import pandas as pd

    required = {
        "level", "geoid", "parent_level", "parent_geoid",
        "parent_spatial_node_id", "spatial_node_id",
        "hierarchy_depth_after_equality_collapse",
        "geometry_relation_to_parent", "merged_with_parent"
    }
    missing = required - set(mapping.columns)
    if missing:
        raise RuntimeError(f"TIGER topology audit mapping missing columns: {sorted(missing)}")

    m = mapping.copy()
    for col in required:
        m[col] = m[col].astype(str).str.strip()

    if m.duplicated(["level", "geoid"]).any():
        raise RuntimeError("Duplicate (level, GEOID) rows in TIGER topology audit mapping.")

    if not set(m["level"]).issubset(set(LEVELS)):
        raise RuntimeError("Unexpected level value in TIGER topology audit mapping.")

    # A canonical node is rejected if its own direct-parent relation failed.
    rejected_nodes: dict[str, set[str]] = defaultdict(set)
    bad_rows = m[~m["geometry_relation_to_parent"].isin(ACCEPT_STATUSES)]
    for row in bad_rows.itertuples(index=False):
        rejected_nodes[row.spatial_node_id].add(row.geometry_relation_to_parent or "invalid_relation")

    # Any recorded non-touch sibling intersection invalidates both sibling
    # spatial nodes. Their descendants are rejected as a whole subtree so
    # that no accepted node is left with a missing or semantically broken parent.
    if sibling_pairs is not None and len(sibling_pairs):
        required_pairs = {"level", "geoid_a", "geoid_b", "relationship"}
        if not required_pairs.issubset(sibling_pairs.columns):
            raise RuntimeError("TIGER topology audit sibling_overlap_pairs.csv has an unexpected schema.")
        lookup = m.set_index(["level", "geoid"])["spatial_node_id"].to_dict()
        for pair in sibling_pairs.itertuples(index=False):
            a = lookup.get((str(pair.level), str(pair.geoid_a)))
            b = lookup.get((str(pair.level), str(pair.geoid_b)))
            if not a or not b:
                raise RuntimeError(
                    f"Sibling conflict refers to an unmapped source feature: "
                    f"{pair.level}/{pair.geoid_a}, {pair.geoid_b}"
                )
            reason = f"sibling_conflict:{pair.relationship}"
            rejected_nodes[a].add(reason)
            rejected_nodes[b].add(reason)

    # Build the canonical parent -> children relation from representative
    # records. Equal child rows map to their parent's canonical node and
    # therefore do not create another graph node or edge.
    representatives = m[
        m["geometry_relation_to_parent"].isin(REP_STATUSES)
        & (m["spatial_node_id"] == (m["level"] + ":" + m["geoid"]))
    ].copy()

    if representatives["spatial_node_id"].duplicated().any():
        raise RuntimeError("Canonical spatial node IDs are not unique.")

    children_by_parent: dict[str, list[str]] = defaultdict(list)
    for row in representatives.itertuples(index=False):
        if row.parent_spatial_node_id and row.parent_spatial_node_id != row.spatial_node_id:
            children_by_parent[row.parent_spatial_node_id].append(row.spatial_node_id)

    # Propagate any rejection down the complete descendant subtree.
    queue = list(rejected_nodes.keys())
    visited = set(queue)
    while queue:
        parent_id = queue.pop()
        for child_id in children_by_parent.get(parent_id, []):
            if child_id not in visited:
                visited.add(child_id)
                rejected_nodes[child_id].add(f"ancestor_rejected:{parent_id}")
                queue.append(child_id)
            else:
                rejected_nodes[child_id].add(f"ancestor_rejected:{parent_id}")

    def reasons_for(row):
        reasons = rejected_nodes.get(row.spatial_node_id)
        if reasons:
            return ";".join(sorted(reasons))
        if row.geometry_relation_to_parent not in ACCEPT_STATUSES:
            return row.geometry_relation_to_parent
        return ""

    m["reject_reason"] = [reasons_for(r) for r in m.itertuples(index=False)]
    m["dataset_status"] = [
        "ACCEPTED" if (r.geometry_relation_to_parent in ACCEPT_STATUSES
                       and not r.reject_reason) else "REJECTED"
        for r in m.itertuples(index=False)
    ]

    accepted = m[m["dataset_status"] == "ACCEPTED"].copy()
    rejected = m[m["dataset_status"] == "REJECTED"].copy()

    # Every accepted identity must map to an accepted canonical node.
    reps = accepted[
        accepted["geometry_relation_to_parent"].isin(REP_STATUSES)
        & (accepted["spatial_node_id"] == (accepted["level"] + ":" + accepted["geoid"]))
    ].copy()

    node_ids = set(reps["spatial_node_id"])
    if accepted["spatial_node_id"].map(lambda x: x in node_ids).eq(False).any():
        missing_ids = accepted.loc[
            ~accepted["spatial_node_id"].isin(node_ids),
            ["level", "geoid", "spatial_node_id", "geometry_relation_to_parent"]
        ].head(20)
        raise RuntimeError(
            "An accepted identity maps to a missing/rejected canonical node:\n"
            + missing_ids.to_string(index=False)
        )

    # Equality rows must map to the exact canonical parent node.
    equal = accepted[accepted["geometry_relation_to_parent"] == "equal_parent_child"]
    for row in equal.itertuples(index=False):
        if row.spatial_node_id != row.parent_spatial_node_id:
            raise RuntimeError(
                f"Equality collapse mismatch for {row.level}/{row.geoid}: "
                "spatial_node_id != parent_spatial_node_id"
            )

    # Canonical membership counts preserve all accepted administrative identities.
    member_counts = accepted.groupby("spatial_node_id").size().to_dict()
    reps["member_count"] = reps["spatial_node_id"].map(member_counts).astype(int)
    reps["hierarchy_depth"] = reps["hierarchy_depth_after_equality_collapse"].astype(int)

    # Edges are exactly the accepted strict parent-child relations.
    edges = reps[reps["geometry_relation_to_parent"] == "strictly_covered"].copy()
    edges = edges[[
        "parent_spatial_node_id", "spatial_node_id", "level", "geoid",
        "hierarchy_depth"
    ]].rename(columns={
        "parent_spatial_node_id": "parent_spatial_node_id",
        "spatial_node_id": "child_spatial_node_id",
        "level": "child_level",
        "geoid": "child_geoid",
        "hierarchy_depth": "child_depth",
    })

    # Validate node-parent structure, indegrees, acyclicity and components.
    node_records = reps.set_index("spatial_node_id", drop=False)
    indegree = {node_id: 0 for node_id in node_ids}
    parent_of = {}
    for row in edges.itertuples(index=False):
        parent_id = row.parent_spatial_node_id
        child_id = row.child_spatial_node_id
        if parent_id not in node_ids:
            raise RuntimeError(f"Missing accepted parent node {parent_id} for {child_id}")
        if child_id in parent_of:
            raise RuntimeError(f"Multiple parents for canonical node {child_id}")
        parent_of[child_id] = parent_id
        indegree[child_id] += 1

    roots = [node_id for node_id, degree in indegree.items() if degree == 0]
    non_roots = node_ids - set(roots)
    if set(parent_of) != non_roots:
        raise RuntimeError("Some accepted non-root nodes do not have exactly one parent edge.")
    if any(degree > 1 for degree in indegree.values()):
        raise RuntimeError("Forest validation failed: node has more than one parent.")

    # Union-find detects cycles and counts undirected components.
    dsu = {node_id: node_id for node_id in node_ids}

    def find(x):
        while dsu[x] != x:
            dsu[x] = dsu[dsu[x]]
            x = dsu[x]
        return x

    for row in edges.itertuples(index=False):
        a, b = find(row.parent_spatial_node_id), find(row.child_spatial_node_id)
        if a == b:
            raise RuntimeError(f"Cycle detected at edge {row.parent_spatial_node_id}->{row.child_spatial_node_id}")
        dsu[b] = a

    components = len({find(node_id) for node_id in node_ids})
    if components != len(roots):
        raise RuntimeError(
            f"Forest component/root mismatch: components={components}, roots={len(roots)}"
        )

    # Parent-depth consistency and deterministic root propagation.
    depth_by_node = {
        row.spatial_node_id: int(row.hierarchy_depth)
        for row in reps.itertuples(index=False)
    }
    root_by_node = {}
    for node_id in sorted(node_ids, key=lambda x: (depth_by_node[x], x)):
        parent_id = parent_of.get(node_id, "")
        if not parent_id:
            root_by_node[node_id] = node_id
        else:
            if parent_id not in root_by_node:
                raise RuntimeError(f"Parent root unresolved for {node_id}: {parent_id}")
            if depth_by_node[node_id] != depth_by_node[parent_id] + 1:
                raise RuntimeError(f"Depth discontinuity on edge {parent_id}->{node_id}")
            root_by_node[node_id] = root_by_node[parent_id]

    reps["root_spatial_node_id"] = reps["spatial_node_id"].map(root_by_node)
    reps["parent_spatial_node_id"] = reps["parent_spatial_node_id"].fillna("")
    reps["semantic_role"] = "UNASSIGNED"
    reps["dtf_operation"] = ""
    reps["class_id"] = ""

    # The current TIGER audit should yield 58 County roots and no sibling conflicts.
    root_levels = reps[reps["spatial_node_id"].isin(roots)]["level"].value_counts().to_dict()
    if any(reps.loc[reps["spatial_node_id"].isin(roots), "level"] != "county"):
        raise RuntimeError("A forest root is not a County node.")

    stats = {
        "source_identity_records": int(len(m)),
        "accepted_original_units": int(len(accepted)),
        "rejected_original_units": int(len(rejected)),
        "equality_identity_records_accepted": int(len(equal)),
        "canonical_spatial_nodes": int(len(reps)),
        "strict_containment_edges": int(len(edges)),
        "root_count": int(len(roots)),
        "connected_components": int(components),
        "max_depth": int(reps["hierarchy_depth"].max()),
        "depth_distribution": {
            str(int(k)): int(v)
            for k, v in reps.groupby("hierarchy_depth").size().items()
        },
        "root_levels": {str(k): int(v) for k, v in root_levels.items()},
        "reject_reasons": {
            str(k): int(v)
            for k, v in rejected["reject_reason"].value_counts().items()
        },
        "forest_valid": True,
        "sibling_conflicts_present": bool(sibling_pairs is not None and len(sibling_pairs) > 0),
    }

    # Canonical node CSV uses explicit, stable column names.
    nodes = reps[[
        "spatial_node_id", "level", "geoid", "parent_spatial_node_id",
        "root_spatial_node_id", "hierarchy_depth", "member_count",
        "semantic_role", "dtf_operation", "class_id"
    ]].copy().rename(columns={
        "level": "representative_level",
        "geoid": "representative_geoid",
    })

    identity_cols = [
        "level", "geoid", "parent_level", "parent_geoid",
        "parent_spatial_node_id", "spatial_node_id",
        "hierarchy_depth_after_equality_collapse",
        "geometry_relation_to_parent", "merged_with_parent",
        "dataset_status", "reject_reason"
    ]
    identity = m[identity_cols].copy()

    accepted_out = identity[identity["dataset_status"] == "ACCEPTED"].copy()
    rejected_out = identity[identity["dataset_status"] == "REJECTED"].copy()

    return {
        "mapping": m,
        "identity": identity,
        "accepted": accepted_out,
        "rejected": rejected_out,
        "nodes": nodes,
        "nodes_internal": reps,
        "edges": edges,
        "stats": stats,
        "root_by_node": root_by_node,
    }


def self_test():
    import pandas as pd
    rows = [
        # County root
        ["county", "06001", "state", "06", "", "county:06001", "1", "valid", "false"],
        # Tract strictly contained by County
        ["tract", "06001000100", "county", "06001", "county:06001", "tract:06001000100", "2", "strictly_covered", "false"],
        # BG exactly equal to its Tract; merge into Tract spatial node
        ["bg", "060010001001", "tract", "06001000100", "tract:06001000100", "tract:06001000100", "2", "equal_parent_child", "true"],
        # Block strictly contained by the canonical Tract/BG node
        ["block", "060010001001001", "bg", "060010001001", "tract:06001000100", "block:060010001001001", "3", "strictly_covered", "false"],
        # A second County root
        ["county", "06003", "state", "06", "", "county:06003", "1", "valid", "false"],
        # Rejected Block
        ["block", "060030001001001", "bg", "060030001001", "bg:060030001001", "block:060030001001001", "4", "not_covered", "false"],
    ]
    cols = [
        "level", "geoid", "parent_level", "parent_geoid",
        "parent_spatial_node_id", "spatial_node_id",
        "hierarchy_depth_after_equality_collapse",
        "geometry_relation_to_parent", "merged_with_parent"
    ]
    mapping = pd.DataFrame(rows, columns=cols)
    plan = validate_and_build_plan(mapping, pd.DataFrame(columns=["level", "geoid_a", "geoid_b", "relationship"]))
    assert plan["stats"]["source_identity_records"] == 6
    assert plan["stats"]["accepted_original_units"] == 5
    assert plan["stats"]["rejected_original_units"] == 1
    assert plan["stats"]["canonical_spatial_nodes"] == 4
    assert plan["stats"]["strict_containment_edges"] == 2
    assert plan["stats"]["root_count"] == 2
    assert plan["stats"]["connected_components"] == 2
    assert int(plan["nodes"].loc[plan["nodes"]["spatial_node_id"] == "tract:06001000100", "member_count"].iloc[0]) == 2

    # A sibling conflict rejects both siblings and their descendants.
    pairs = pd.DataFrame([{
        "level": "tract", "geoid_a": "06001000100",
        "geoid_b": "06001000200", "relationship": "interior_overlap"
    }])
    mapping2 = pd.concat([
        mapping,
        pd.DataFrame([[
            "tract", "06001000200", "county", "06001", "county:06001",
            "tract:06001000200", "2", "strictly_covered", "false"
        ], [
            "block", "060010002001001", "bg", "060010002001",
            "tract:06001000200", "block:060010002001001", "3",
            "strictly_covered", "false"
        ]], columns=cols)
    ], ignore_index=True)
    plan2 = validate_and_build_plan(mapping2, pairs)
    assert "tract:06001000100" not in set(plan2["nodes"]["spatial_node_id"])
    assert "tract:06001000200" not in set(plan2["nodes"]["spatial_node_id"])
    assert "block:060010002001001" not in set(plan2["nodes"]["spatial_node_id"])
    print("SELF-TEST PASS: accept/reject, equality collapse, forest roots, components, cycle guard, sibling-conflict cascade.")


def main():
    ap = argparse.ArgumentParser(description="TIGER geometry-qualified dataset builder")
    ap.add_argument("--data-dir", default=r"E:\dataset")
    ap.add_argument("--audit-dir", default="")
    ap.add_argument("--out", default=r"E:\dataset\TIGER_prepared")
    ap.add_argument("--chunk-size", type=int, default=10000)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        self_test()
        return

    import geopandas as gpd
    import pandas as pd
    import pyogrio
    from shapely.geometry.base import BaseGeometry

    data_dir = Path(args.data_dir)
    if not args.audit_dir:
        ap.error("--audit-dir must explicitly identify a completed topology audit")
    audit_dir = Path(args.audit_dir)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = out_root / f"run_{stamp}"
    run_dir.mkdir(parents=True, exist_ok=False)
    log_path = run_dir / "run.log"
    started = time.time()

    log("TIGER accepted-performance-dataset build started.", log_path)
    log(f"Data directory: {data_dir}", log_path)
    log(f"TIGER topology audit directory: {audit_dir}", log_path)
    log(f"Output directory: {run_dir}", log_path)

    mapping_path = audit_dir / "spatial_node_mapping.csv"
    manifest_path = audit_dir / "input_manifest.csv"
    sibling_summary_path = audit_dir / "sibling_overlap_summary.csv"
    sibling_pairs_path = audit_dir / "sibling_overlap_pairs.csv"
    for p in (mapping_path, manifest_path, sibling_summary_path, sibling_pairs_path):
        if not p.is_file():
            raise FileNotFoundError(f"Required TIGER topology audit file missing: {p}")

    # Verify the exact same four source ZIPs used by TIGER topology audit.
    source_manifest = pd.read_csv(manifest_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    hash_rows = []
    for row in source_manifest.itertuples(index=False):
        source_path = data_dir / row.file
        if not source_path.is_file():
            raise FileNotFoundError(f"Missing TIGER input: {source_path}")
        actual_hash = sha256_file(source_path)
        if actual_hash.lower() != str(row.sha256).lower():
            raise RuntimeError(
                f"Input SHA-256 mismatch for {row.file}; refusing to combine audit with different data."
            )
        hash_rows.append({
            "file": row.file, "bytes": source_path.stat().st_size,
            "sha256": actual_hash, "matches_B5_2_audit": True
        })
    log("All four input ZIP SHA-256 values match TIGER topology audit.", log_path)

    # TIGER topology audit sibling overlap audit must be clean. Touch-only pairs are permitted.
    sibling_summary = pd.read_csv(sibling_summary_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    conflict_cols = [
        "equal_pairs", "sibling_containment_pairs", "interior_overlap_pairs",
        "other_intersection_pairs", "overlap_pairs_total"
    ]
    for col in conflict_cols:
        if col not in sibling_summary.columns:
            raise RuntimeError(f"Missing sibling summary column: {col}")
        if pd.to_numeric(sibling_summary[col], errors="coerce").fillna(0).sum() != 0:
            log(f"Sibling conflicts detected in {col}; conflicting nodes and descendants will be rejected.", log_path)

    if sibling_pairs_path.stat().st_size > 0:
        sibling_pairs = pd.read_csv(sibling_pairs_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    else:
        sibling_pairs = pd.DataFrame(columns=["level", "parent_geoid", "geoid_a", "geoid_b", "relationship"])
    if "overlap_pairs_total" in sibling_summary.columns:
        reported_conflicts = int(pd.to_numeric(
            sibling_summary["overlap_pairs_total"], errors="coerce"
        ).fillna(0).sum())
        if reported_conflicts != len(sibling_pairs):
            raise RuntimeError(
                f"TIGER topology audit sibling summary/pair detail mismatch: summary={reported_conflicts}, "
                f"pair rows={len(sibling_pairs)}. Refusing to build an incomplete performance dataset."
            )
    mapping = pd.read_csv(mapping_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    log(f"Loaded {len(mapping):,} original identity records from TIGER topology audit.", log_path)

    plan = validate_and_build_plan(mapping, sibling_pairs)
    stats = plan["stats"]
    log(
        f"Classification: accepted original={stats['accepted_original_units']:,}; "
        f"rejected={stats['rejected_original_units']:,}; "
        f"canonical nodes={stats['canonical_spatial_nodes']:,}; "
        f"edges={stats['strict_containment_edges']:,}; roots={stats['root_count']:,}.",
        log_path
    )

    # Persist identity, accepted/rejected lists, canonical nodes and edges.
    write_csv(plan["identity"], run_dir / "identity_mapping.csv")
    write_csv(plan["accepted"], run_dir / "accepted_original_features.csv")
    write_csv(plan["rejected"], run_dir / "rejected_features.csv")
    write_csv(plan["nodes"], run_dir / "canonical_spatial_nodes.csv")
    write_csv(plan["edges"], run_dir / "forest_edges.csv")
    depth_df = (
        plan["nodes"].groupby("hierarchy_depth").size()
        .rename("canonical_node_count").reset_index()
        .sort_values("hierarchy_depth")
    )
    write_csv(depth_df, run_dir / "forest_depth_distribution.csv")
    write_csv(sibling_summary, run_dir / "sibling_overlap_summary.csv")
    write_csv(pd.DataFrame(hash_rows), run_dir / "source_manifest_verified.csv")

    # Build lookup tables for chunked geometry extraction.
    map_cols = [
        "spatial_node_id", "parent_spatial_node_id",
        "geometry_relation_to_parent", "dataset_status"
    ]
    mapping_index = {}
    for level in LEVELS:
        sub = plan["mapping"][plan["mapping"]["level"] == level].copy()
        sub = sub.set_index("geoid")
        mapping_index[level] = sub[map_cols]

    nodes_internal = plan["nodes_internal"].copy()
    nodes_by_id = nodes_internal.set_index("spatial_node_id")
    nodes_by_id = nodes_by_id[[
        "parent_spatial_node_id", "root_spatial_node_id",
        "hierarchy_depth", "member_count"
    ]]

    gpkg_path = run_dir / "TIGER.gpkg"
    if gpkg_path.exists():
        raise FileExistsError(gpkg_path)

    # Read source metadata from TIGER topology audit manifest; stream all layers to bound memory.
    manifest_by_file = {row["file"]: row for row in hash_rows}
    audit_manifest_by_file = {str(row.file): row for row in source_manifest.itertuples(index=False)}
    source_rows = []
    output_nodes_written = 0
    chunk_size = max(1000, int(args.chunk_size))
    gpkg_created = False
    source_crs = None

    for level in LEVELS:
        filename = FILES[level]
        meta = audit_manifest_by_file[filename]
        source_path = data_dir / filename
        layer = str(meta.layer)
        id_field = str(meta.id_field)
        info = pyogrio.read_info(vsi_zip(source_path), layer=layer)
        total = int(info.get("features") or 0)
        if total <= 0:
            raise RuntimeError(f"GDAL reported no features for {filename}.")
        this_crs = str(info.get("crs", ""))
        if not this_crs or this_crs.lower() == "none":
            raise RuntimeError(f"Missing CRS for {filename}.")
        if source_crs is None:
            source_crs = this_crs
        elif this_crs != source_crs:
            raise RuntimeError(f"CRS mismatch: {filename} has {this_crs}, expected {source_crs}.")

        read_ca = 0
        written_level = 0
        for offset in range(0, total, chunk_size):
            chunk = pyogrio.read_dataframe(
                vsi_zip(source_path), layer=layer, columns=[id_field],
                read_geometry=True, skip_features=offset, max_features=chunk_size
            )
            if chunk.empty:
                break
            chunk["geoid"] = chunk[id_field].astype("string").str.strip()
            chunk = chunk[chunk["geoid"].notna()].copy()
            chunk["geoid"] = chunk["geoid"].astype(str)
            chunk = chunk[chunk["geoid"].str.startswith("06")].copy()
            if chunk.empty:
                continue

            read_ca += len(chunk)
            meta_chunk = mapping_index[level].reindex(chunk["geoid"].tolist())
            if meta_chunk["spatial_node_id"].isna().any():
                missing_ids = chunk.loc[meta_chunk["spatial_node_id"].isna().to_numpy(), "geoid"].head(20).tolist()
                raise RuntimeError(f"Source geometries missing from TIGER topology audit mapping ({level}): {missing_ids}")

            geoms = chunk["geometry"].tolist()
            for gid, geom in zip(chunk["geoid"].tolist(), geoms):
                if geom is None or geom.is_empty or not geom.is_valid:
                    raise RuntimeError(f"Geometry validity changed since TIGER topology audit: {level}/{gid}")

            spatial_ids = meta_chunk["spatial_node_id"].tolist()
            status = meta_chunk["geometry_relation_to_parent"].tolist()
            dataset_status = meta_chunk["dataset_status"].tolist()
            representative_mask = [
                ds == "ACCEPTED"
                and rel in REP_STATUSES
                and sid == f"{level}:{gid}"
                for gid, sid, rel, ds in zip(chunk["geoid"].tolist(), spatial_ids, status, dataset_status)
            ]

            if any(representative_mask):
                selected = chunk.loc[representative_mask, ["geoid", "geometry"]].copy()
                selected_ids = [
                    sid for sid, keep in zip(spatial_ids, representative_mask) if keep
                ]
                selected["spatial_node_id"] = selected_ids
                node_meta = nodes_by_id.reindex(selected_ids)
                if node_meta["root_spatial_node_id"].isna().any():
                    raise RuntimeError(f"Canonical node metadata missing while exporting {level}.")
                selected["parent_spatial_node_id"] = node_meta["parent_spatial_node_id"].fillna("").to_numpy()
                selected["root_spatial_node_id"] = node_meta["root_spatial_node_id"].to_numpy()
                selected["representative_level"] = level
                selected["representative_geoid"] = selected["geoid"].astype(str)
                selected["hierarchy_depth"] = node_meta["hierarchy_depth"].astype(int).to_numpy()
                selected["member_count"] = node_meta["member_count"].astype(int).to_numpy()
                selected["semantic_role"] = "UNASSIGNED"
                selected["dtf_operation"] = ""
                selected["class_id"] = ""
                out_gdf = gpd.GeoDataFrame(selected, geometry="geometry", crs=source_crs)
                pyogrio.write_dataframe(
                    out_gdf, str(gpkg_path), layer="spatial_nodes", driver="GPKG",
                    append=gpkg_created, geometry_type="Unknown"
                )
                gpkg_created = True
                written = len(out_gdf)
                written_level += written
                output_nodes_written += written

            if offset == 0 or offset + chunk_size >= total or (offset // chunk_size) % 10 == 0:
                log(
                    f"{level}: source rows {min(offset + len(chunk), total):,}/{total:,}; "
                    f"California rows {read_ca:,}; canonical geometries written {written_level:,}.",
                    log_path
                )

        expected_level_rows = int((plan["mapping"]["level"] == level).sum())
        if read_ca != expected_level_rows:
            raise RuntimeError(
                f"{level} source/mapping count mismatch: read California={read_ca:,}, "
                f"TIGER topology audit mapping={expected_level_rows:,}."
            )
        source_rows.append({
            "level": level,
            "source_file": filename,
            "california_features_read": read_ca,
            "canonical_geometries_written": written_level,
            "expected_mapping_records": expected_level_rows,
        })

    if not gpkg_created:
        raise RuntimeError("No canonical geometries were written to GeoPackage.")

    gpkg_info = pyogrio.read_info(str(gpkg_path), layer="spatial_nodes")
    gpkg_count = int(gpkg_info.get("features") or 0)
    if gpkg_count != stats["canonical_spatial_nodes"] or output_nodes_written != gpkg_count:
        raise RuntimeError(
            f"GeoPackage feature count mismatch: expected {stats['canonical_spatial_nodes']:,}, "
            f"written={output_nodes_written:,}, GDAL reports={gpkg_count:,}."
        )

    # Verify layer CRS and final file hash.
    gpkg_crs = str(gpkg_info.get("crs", ""))
    if gpkg_crs and gpkg_crs != source_crs:
        raise RuntimeError(f"GeoPackage CRS mismatch: {gpkg_crs} != {source_crs}.")
    gpkg_hash = sha256_file(gpkg_path)
    gpkg_bytes = gpkg_path.stat().st_size

    # Final report and machine-readable manifest.
    summary = {
        "title": "TIGER geometry-qualified dataset",
        "dataset_name": "TIGER",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_crs": source_crs,
        "area_crs_used_in_B5_2_sibling_audit": "EPSG:3310",
        "b5_2_audit_dir": str(audit_dir),
        "data_dir": str(data_dir),
        "source_hashes_verified": True,
        "counts": stats,
        "source_layers": source_rows,
        "geopackage": {
            "file": gpkg_path.name,
            "layer": "spatial_nodes",
            "features": gpkg_count,
            "bytes": gpkg_bytes,
            "sha256": gpkg_hash,
            "crs": gpkg_crs or source_crs,
        },
        "semantic_mapping": {
            "semantic_role": "UNASSIGNED",
            "dtf_operation": "UNASSIGNED",
            "class_id": "UNASSIGNED",
            "note": "No PAINT/HOLE or class priority is inferred from administrative hierarchy."
        },
        "production_v9_modified": False,
        "dtf_performance_benchmark_executed": False,
        "elapsed_seconds": round(time.time() - started, 3),
    }
    (run_dir / "forest_validation.json").write_text(
        json.dumps({
            "forest_valid": stats["forest_valid"],
            "canonical_spatial_nodes": stats["canonical_spatial_nodes"],
            "strict_containment_edges": stats["strict_containment_edges"],
            "root_count": stats["root_count"],
            "connected_components": stats["connected_components"],
            "max_depth": stats["max_depth"],
            "depth_distribution": stats["depth_distribution"],
            "root_levels": stats["root_levels"],
            "parent_uniqueness": True,
            "acyclic": True,
            "all_nodes_reachable_from_one_of_the_roots": True,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    (run_dir / "performance_dataset_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (run_dir / "source_layer_export.csv").write_text(
        pd.DataFrame(source_rows).to_csv(index=False), encoding="utf-8-sig"
    )

    report = [
        "# TIGER — TIGER/Line 2026 合格性能数据集构建报告",
        "",
        f"- 生成时间：{summary['created_at']}",
        f"- TIGER topology audit 审计目录：`{audit_dir}`",
        f"- 源 CRS：`{source_crs}`",
        f"- V9 生产源码修改：否",
        f"- DTF 性能计时：未执行（本阶段只构建并验证数据集）",
        "",
        "## 1. 自动准入结果",
        "",
        "| 指标 | 数量 |",
        "|---|---:|",
        f"| 原始行政身份记录 | {stats['source_identity_records']:,} |",
        f"| 合格原始行政单元 | {stats['accepted_original_units']:,} |",
        f"| Reject 原始行政单元 | {stats['rejected_original_units']:,} |",
        f"| 几何相等的合格身份记录 | {stats['equality_identity_records_accepted']:,} |",
        f"| 唯一空间节点 | {stats['canonical_spatial_nodes']:,} |",
        f"| 严格包含边 | {stats['strict_containment_edges']:,} |",
        f"| 森林根节点 | {stats['root_count']:,} |",
        f"| 连通分量 | {stats['connected_components']:,} |",
        f"| 最大深度 | {stats['max_depth']} |",
        "",
        "Reject 规则：父子关系不符合 TIGER topology audit 几何审计、无效/缺失几何，或涉及同级非边界接触冲突的节点均 Reject；",
        "拒绝节点的全部后代一并 Reject，避免产生缺失父节点的残缺森林。仅边界接触不构成 Reject。",
        "",
        "## 2. 深度分布",
        "",
        "| 合并后深度 | 唯一空间节点 |",
        "|---:|---:|",
    ]
    for depth, count in sorted(stats["depth_distribution"].items(), key=lambda x: int(x[0])):
        report.append(f"| {depth} | {count:,} |")
    report += [
        "",
        "## 3. 森林结构验证",
        "",
        f"- 森林验证：{'PASS' if stats['forest_valid'] else 'FAIL'}",
        f"- 根节点类型：{json.dumps(stats['root_levels'], ensure_ascii=False)}",
        "- 每个非根节点恰有一个父节点。",
        "- 所有父节点均存在于合格空间节点集合。",
        "- 无环；连通分量数等于根节点数。",
        "- 所有保留节点均可沿父链到达一个 County 根节点。",
        "",
        "## 4. 空间节点与身份保留",
        "",
        "父子几何精确相等时，只保留一个 canonical spatial node；原始行政身份仍保存在 `identity_mapping.csv`。",
        "GPKG 每个 canonical node 只写入一份代表几何，避免重复几何进入算法数据集。",
        "",
        "## 5. 算法语义限制",
        "",
        "**本数据集已完成几何准入和森林结构验证，但尚未分配 DTF 的 PAINT/HOLE 操作、类别 ID 或优先级。**",
        "行政层级不能自动等同于 PAINT/HOLE 语义。`semantic_role=UNASSIGNED` 是有意保留的状态，",
        "避免把行政区划关系误写成真实的填充/挖空含义。后续性能运行前须单独冻结语义映射和栅格参数。",
        "",
        "## 6. 主要输出",
        "",
        f"- `TIGER.gpkg`：{stats['canonical_spatial_nodes']:,} 个合格 canonical spatial node 几何。",
        "- `canonical_spatial_nodes.csv`：节点、父节点、根节点、深度和身份成员数。",
        "- `forest_edges.csv`：严格包含关系边。",
        "- `accepted_original_features.csv`：全部合格原始行政身份记录。",
        "- `rejected_features.csv`：全部 Reject 记录及原因。",
        "- `identity_mapping.csv`：完整身份到 canonical node 的映射。",
        "- `forest_validation.json`：机器可读森林验证结果。",
        "",
        f"- GPKG 大小：{gpkg_bytes:,} bytes",
        f"- GPKG SHA-256：`{gpkg_hash}`",
        f"- 总耗时：{summary['elapsed_seconds']} 秒",
    ]
    (run_dir / "TIGER_preparation_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")

    # Finalize the log before hashing so every checksum in SHA256SUMS is stable.
    evidence_zip = out_root / f"TIGER_preparation_evidence_{stamp}.zip"
    log(f"Completed. Canonical GPKG features: {gpkg_count:,}.", log_path)
    log(f"Local performance dataset: {gpkg_path}", log_path)
    log(f"GeoPackage SHA-256: {gpkg_hash}", log_path)
    log(f"Evidence ZIP target: {evidence_zip}", log_path)

    # Checksums include the local GeoPackage; the evidence ZIP intentionally
    # excludes the potentially large GPKG but records its exact SHA-256.
    checksum_lines = []
    for p in sorted(run_dir.iterdir()):
        if p.is_file() and p.name not in {"SHA256SUMS.txt"}:
            checksum_lines.append(f"{sha256_file(p)}  {p.name}")
    (run_dir / "SHA256SUMS.txt").write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    with zipfile.ZipFile(evidence_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(run_dir.iterdir()):
            if p.is_file() and p.name != gpkg_path.name:
                zf.write(p, arcname=f"{run_dir.name}/{p.name}")

    print("\nTIGER PREPARATION SUCCESS")
    print(f"Performance GeoPackage: {gpkg_path}")
    print(f"Evidence ZIP: {evidence_zip}")
    print(f"Report: {run_dir / 'TIGER_preparation_report.md'}")
    print("Note: PAINT/HOLE and class mapping remain UNASSIGNED.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("\nERROR:", exc, file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)
