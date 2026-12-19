# SPDX-License-Identifier: GPL-3.0-or-later
"""BCF 2.1: issues go back to Revit / Navisworks / Solibri / Bonsai pointing at the elements."""
from __future__ import annotations

import uuid
import zipfile
from xml.sax.saxutils import escape, quoteattr

from .export_ifc import NAMESPACE, ifc_guid

PRIORITY = {"critical": "Critical", "major": "Major", "minor": "Minor"}


def _point(tag, xyz):
    return f"<{tag}><X>{xyz[0]:.3f}</X><Y>{xyz[1]:.3f}</Y><Z>{xyz[2]:.3f}</Z></{tag}>"


def write_bcf(issues: list, path, timestamp: str = "2000-01-01T00:00:00Z") -> dict:
    head = '<?xml version="1.0" encoding="UTF-8"?>\n'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        # A fixed entry time, taken from the stamp the caller gives, so the archive is a pure
        # function of the model rather than of the clock: re-export the same document and the
        # bytes are the same, which is what lets the export rows in the document describe it.
        fixed = (1980, 1, 1, 0, 0, 0)

        def write(name, text):
            info = zipfile.ZipInfo(name, date_time=fixed)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, text)

        write("bcf.version", head + '<Version VersionId="2.1"><DetailedVersion>2.1</DetailedVersion></Version>')
        for issue in issues:
            topic = str(uuid.uuid5(NAMESPACE, "topic:" + issue["id"]))
            view = str(uuid.uuid5(NAMESPACE, "view:" + issue["id"]))
            write(f"{topic}/markup.bcf", head + "<Markup>"
                       f'<Topic Guid="{topic}" TopicType="Clash" TopicStatus="Open">'
                       f"<Title>{escape(issue['id'] + ' ' + issue['title'])}</Title>"
                       f"<Priority>{PRIORITY[issue['severity']]}</Priority>"
                       f"<CreationDate>{escape(timestamp)}</CreationDate>"
                       "<CreationAuthor>unified_bim</CreationAuthor>"
                       f"<Description>{escape(issue['detail'] + ' ' + issue['suggestion'])}</Description></Topic>"
                       f'<Viewpoints Guid="{view}"><Viewpoint>viewpoint.bcfv</Viewpoint></Viewpoints></Markup>')
            target = [v / 1000.0 for v in issue["location"]]  # BCF cameras are in metres
            eye = [target[0] - 3.0, target[1] - 3.0, target[2] + 3.0]
            direction = [t - e for t, e in zip(target, eye)]
            length = sum(v * v for v in direction) ** 0.5
            direction = [v / length for v in direction]
            up = [-direction[2] * direction[0], -direction[2] * direction[1], 1 - direction[2] ** 2]
            length = sum(v * v for v in up) ** 0.5
            components = "".join(f"<Component IfcGuid={quoteattr(ifc_guid(e))}/>" for e in issue["elements"])
            write(f"{topic}/viewpoint.bcfv", head + f'<VisualizationInfo Guid="{view}"><Components>'
                       + (f"<Selection>{components}</Selection>" if components else "")
                       + '<Visibility DefaultVisibility="true"/></Components><PerspectiveCamera>'
                       + _point("CameraViewPoint", eye) + _point("CameraDirection", direction)
                       + _point("CameraUpVector", [v / length for v in up])
                       + "<FieldOfView>60</FieldOfView></PerspectiveCamera></VisualizationInfo>")
    return {"path": str(path), "topics": len(issues)}
