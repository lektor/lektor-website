# -*- coding: utf-8 -*-
import re
from email.policy import EmailPolicy
from functools import cached_property
from urllib.parse import urlsplit

import readme_renderer.markdown
import readme_renderer.rst
import readme_renderer.txt
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from lektor.pluginsystem import Plugin

_RENDERERS = {
    None: readme_renderer.rst,  # Default if description_content_type is None
    '': readme_renderer.rst,  # Default if description_content_type is None
    'text/plain': readme_renderer.txt,
    'text/x-rst': readme_renderer.rst,
    'text/markdown': readme_renderer.markdown,
}


def normalize_url(url):
    """Normalize project home page URLs."""
    # Normalize any URLS to GitHub project repos.
    m = re.match(
        r"""
            https?://(?:www\.)?github\.com
            / (?P<owner>[^/]+)
            / (?P<project>[^/]+?) (?:\.git)
            /? \Z
        """,
        url,
        flags=re.VERBOSE
    )
    if m:
        return "https://github.com/{owner}/{project}".format(**m.groupdict())
    return url


def extra_project_links(project_urls, home_page):
    """Yield distinct web links from optional PyPI project metadata."""
    seen = {home_page.rstrip('/')}
    for label, url in sorted((project_urls or {}).items()):
        if not isinstance(url, str):
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme not in ('http', 'https') or not parts.hostname:
                continue
        except ValueError:
            continue
        key = normalize_url(url).rstrip('/')
        if key not in seen:
            yield label, url
            seen.add(key)


def parse_header(ct: str) -> tuple[str, dict[str, str]]:
    """Parse a content-type string into a main value and a dictionary of
    parameters.

    This is a replacement for the deprecated ``cgi.parse_header`` function.

    """
    header = EmailPolicy.header_factory("Content-Type", ct)
    return (header.content_type, dict(header.params))


def render_description(value, content_type=None):
    """Render project description.

    This is taken from
    https://github.com/pypa/warehouse/blob/master/warehouse/filters.py
    to ensure compliance and not reinvent the wheel.  We don't
    want to be creative here.

    """
    content_type, parameters = parse_header(content_type or '')

    # Get the appropriate renderer
    renderer = _RENDERERS.get(content_type, readme_renderer.txt)

    # Actually render the given value, this will not only render
    # the value, but also ensure that it's had any disallowed
    # markup removed.
    rendered = renderer.render(value, **parameters)

    # If the content was not rendered, we'll render as plaintext
    # instead. The reason it's necessary to do this instead of
    # just accepting plaintext is that readme_renderer will deal
    # with sanitizing the content.
    if rendered is None:
        rendered = readme_renderer.txt.render(value)

    return rendered


class ProjectDataPlugin(Plugin):
    name = 'Project Data'
    description = u'Retrieve project information from PyPI.'

    @cached_property
    def session(self) -> requests.Session:
        # Configure requests.Session to retry connection errors.
        #
        # The github CI seems to encounter sporadic connection errors when making
        # requests to PyPI.
        s = requests.Session()
        retry_strategy = Retry(total=3, connect=3, backoff_factor=1.0)
        adapter = HTTPAdapter(max_retries=retry_strategy)
        s.mount("https://", adapter)
        return s

    def package_data(self, name, entry_point=None):
        if not entry_point:
            entry_point = 'https://pypi.org/pypi'
        url = '{}/{}/json'.format(entry_point, name)
        resp = self.session.get(url)
        pkg = resp.json()
        data = pkg['info']
        # Erase bad keys that are sometimes returned from the api
        # to handle it in the template.
        # To us, unknown is the same as non-existent.
        data.update({
            key: ""
            for key, val in data.items()
            if type(val) is str and val.strip() == 'UNKNOWN'
        })
        data['short_name'] = name.split('lektor-')[1]
        # Rewrite description as rendered description.
        data['description'] = render_description(
            data['description'], data['description_content_type']
        )
        if not data.get('home_page'):
            data['home_page_label'] = 'PyPI'
            data['home_page'] = f'https://pypi.org/project/{name}/'
        else:
            data['home_page_label'] = 'Homepage'
            data['home_page'] = normalize_url(data['home_page'])
        data['project_links'] = list(extra_project_links(
            data.get('project_urls'), data['home_page']
        ))
        return data

    def github_data(self, owner, repo):
        url = 'https://api.github.com/repos/{}/{}'.format(owner, repo)
        response = self.session.get(url)
        data = response.json()
        return data

    def project_data(self, name):
        data = self.package_data(name)
        # github data not currently used. Commented to save build time.
        # if 'github' in data.get('home_page'):
        #     owner = data['home_page'].split('/')[-2]
        #     repo = data['home_page'].split('/')[-1]
        #     data['gh'] = self.github_data(owner=owner, repo=repo)
        # TODO: support bitbucket
        return data

    def on_setup_env(self, **extra):
        self.env.jinja_env.globals['project_data'] = self.project_data
