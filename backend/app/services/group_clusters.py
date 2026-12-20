"""Assign near-duplicate failure groups of a repository to shared clusters."""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clustering import NOISE, cluster_signatures
from app.config import get_settings
from app.models import FailureGroup, Repository


def recluster_repository(db: Session, repo: Repository) -> dict[str, int]:
    """Cluster the repository's open groups; each cluster is named by its smallest group id.

    Groups outside any cluster, including resolved groups, get a NULL cluster_id.
    """
    settings = get_settings()
    groups = db.scalars(
        select(FailureGroup)
        .where(FailureGroup.repo_id == repo.id)
        .order_by(FailureGroup.id)
        .with_for_update()
    ).all()
    open_groups = [group for group in groups if group.status == "open"]
    labels = cluster_signatures(
        [group.signature for group in open_groups],
        eps=settings.CLUSTER_EPS,
        min_samples=settings.CLUSTER_MIN_SAMPLES,
    )
    members: dict[int, list[int]] = defaultdict(list)
    for group, label in zip(open_groups, labels, strict=True):
        if label != NOISE:
            members[label].append(group.id)
    cluster_of = {group_id: min(ids) for ids in members.values() for group_id in ids}

    for group in groups:
        cluster_id = cluster_of.get(group.id)
        if group.cluster_id != cluster_id:
            group.cluster_id = cluster_id
    db.commit()
    return {
        "groups": len(open_groups),
        "clusters": len(members),
        "clustered_groups": len(cluster_of),
    }
