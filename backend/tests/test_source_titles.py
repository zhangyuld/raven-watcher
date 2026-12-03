"""Only observed tool titles become source labels; subsequent fetches preserve known titles."""
import unittest
from app.modules.runs.graph import collect_sources


class SourceTitleTests(unittest.TestCase):
    """Exercise nested workflow results, missing titles and updates at the source capacity boundary."""

    def test_nested_titles_survive_untitled_fetch_and_deduplicate(self):
        """Keep real search titles without inventing them from snippets or losing original evidence."""
        sources = {}
        collect_sources({'retrieved_at': '2026-10-29T10:00:00Z', 'results': [{'url': 'https://example.org/article', 'title': '  示例网站标题  ', 'content': '正文摘要'}]}, sources)
        collect_sources({'retrieved_at': '2026-10-29T10:01:00Z', 'url': 'https://example.org/article', 'text': '网页内容'}, sources)
        self.assertEqual(sources['https://example.org/article'], {'url': 'https://example.org/article', 'title': '示例网站标题', 'retrieved_at': '2026-10-29T10:01:00Z'})
        collect_sources({'retrieved_at': 'now', 'results': [{'url': 'https://unknown.example', 'title': None}, {'url': 'file:///secret', 'title': '不能使用'}]}, sources)
        self.assertNotIn('title', sources['https://unknown.example'])
        self.assertNotIn('file:///secret', sources)
        for index in range(40):
            collect_sources({'retrieved_at': 'now', 'url': f'https://example.org/{index}'}, sources)
        self.assertEqual(len(sources), 30)
        collect_sources({'retrieved_at': 'latest', 'url': 'https://example.org/article', 'title': '更新的标题'}, sources)
        self.assertEqual(sources['https://example.org/article']['title'], '更新的标题')
