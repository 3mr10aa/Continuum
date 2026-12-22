"""Optional BCF-XML 3.0 topic exchange using IfcOpenShell's bcf-client."""
from __future__ import annotations
from pathlib import Path


class BcfXmlAdapter:
    def __init__(self):
        try:
            from bcf.v3.bcfxml import BcfXml
        except ImportError as exc:
            raise RuntimeError("BCF adapter requires optional dependency 'bcf-client'") from exc
        self.BcfXml=BcfXml

    def create_issue_package(self, output_path, project_name, topics):
        """Write simple issue topics; component selection/viewpoints are separate payloads."""
        if not project_name:
            raise ValueError("BCF project name is required")
        target=Path(output_path); target.parent.mkdir(parents=True,exist_ok=True)
        bcf=self.BcfXml.create_new(project_name=project_name)
        summaries=[]
        for item in topics:
            for required in ("title","description","author"):
                if not item.get(required):
                    raise ValueError(f"BCF topic requires {required}")
            handler=bcf.add_topic(item["title"],item["description"],item["author"],
                                  topic_type=item.get("topic_type","Issue"),
                                  topic_status=item.get("topic_status","Open"))
            summaries.append({"guid":handler.topic.guid,"title":handler.topic.title,
                              "status":getattr(handler.topic,"topic_status",None)})
        bcf.save(target)
        if not target.is_file() or target.stat().st_size==0:
            raise RuntimeError("BCF serializer did not create a non-empty package")
        return {"path":str(target),"topic_count":len(summaries),"topics":summaries,
                "format":"BCF-XML","version":"3.0",
                "viewpoints_or_component_selection_included":False}

    def read_issue_package(self, path):
        source = Path(path)
        if not source.is_file():
            raise FileNotFoundError(source)
        # The version-dispatching loader is the supported entry point: it reads
        # bcf.version and selects the correct BCF-XML implementation (2.1/3.0).
        # Its context manager also closes the extracted package deterministically.
        try:
            from bcf.bcfxml import load
        except ImportError as exc:
            raise RuntimeError("BCF reader requires optional dependency 'bcf-client'") from exc
        with load(source) as bcf:
            topics = []
            for guid, handler in sorted(bcf.topics.items()):
                topic = handler.topic
                topics.append({
                    "guid": guid,
                    "title": topic.title,
                    "description": getattr(topic, "description", None),
                    "status": getattr(topic, "topic_status", None),
                    "type": getattr(topic, "topic_type", None),
                    "comment_count": len(handler.comments),
                    "viewpoint_count": len(handler.viewpoints),
                })
            version_obj = getattr(bcf, "version", None)
            version = (
                getattr(version_obj, "version_id", None)
                or getattr(version_obj, "version", None)
                or (bcf.get_version() if callable(getattr(bcf, "get_version", None)) else None)
            )
            return {
                "version": str(version or "unknown"),
                "project_name": getattr(getattr(bcf, "project", None), "name", None),
                "topic_count": len(topics),
                "topics": topics,
            }
