"""Exact Overpass query identity must survive cache reuse without case aliasing."""
import builtins
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('itinerary_map', Path(__file__).resolve().parents[1] / '.claude/scripts/itinerary-map.py')
MAP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MAP)


class ExactPoiCache(unittest.TestCase):
    def test_case_variants_have_distinct_results_and_repeat_uses_cache(self):
        bbox = [1, 2, 3, 4]
        hit = {'lat': 1, 'lon': 2, 'display': 'Example Cafe'}
        cache = {}
        with patch.object(MAP, '_overpass_query_once', side_effect=[None, hit]) as query:
            self.assertIsNone(MAP.overpass_geocode('example cafe', bbox, cache, True))
            self.assertEqual(hit, MAP.overpass_geocode('Example Cafe', bbox, cache, True))
            self.assertEqual(hit, MAP.overpass_geocode('Example Cafe', bbox, cache, False))
            self.assertIsNone(MAP.overpass_geocode('example cafe', bbox, cache, False))
            self.assertEqual(2, query.call_count)

    def test_old_lowercase_zero_is_not_authority_for_corrected_case(self):
        bbox = [1, 2, 3, 4]
        old_key = 'overpass::example cafe::1.000,2.000,3.000,4.000'
        cache = {old_key: None}
        hit = {'lat': 1, 'lon': 2, 'display': 'Example Cafe'}
        with patch.object(MAP, '_overpass_query_once', return_value=hit) as query:
            self.assertIsNone(MAP.overpass_geocode('Example Cafe', bbox, cache, False))
            query.assert_not_called()
            self.assertEqual(hit, MAP.overpass_geocode('Example Cafe', bbox, cache, True))
            query.assert_called_once_with('Example Cafe', bbox, True)
        self.assertIn(old_key, cache)
        self.assertIsNone(cache[old_key])

    def test_network_error_is_not_cached_as_an_honest_zero(self):
        cache = {}
        with patch.object(MAP, '_overpass_query_once', side_effect=MAP.GeocodeNetworkError('unavailable')):
            with self.assertRaises(MAP.GeocodeNetworkError):
                MAP.overpass_geocode('Example Cafe', [1, 2, 3, 4], cache, True)
        self.assertEqual({}, cache)

    def test_server_side_timeout_is_a_network_error_not_an_honest_zero(self):
        reply = {'elements': [], 'remark': 'runtime error: Query timed out in "query" at line 1 after 26 seconds.'}
        cache = {}
        with patch.object(MAP.urllib.request, 'urlopen', return_value=io.StringIO(json.dumps(reply))), \
                patch.object(MAP.time, 'sleep'):
            with self.assertRaises(MAP.GeocodeNetworkError):
                MAP.overpass_geocode('Example Cafe', [1, 2, 3, 4], cache, True)
        self.assertEqual({}, cache)

    def test_cache_round_trips_non_latin_names_under_a_legacy_default_encoding(self):
        def legacy_open(path, mode='r', encoding=None):
            return builtins.open(path, mode, encoding=encoding or 'cp1252')

        cache = {'example': {'lat': 1, 'lon': 2, 'display': '\u4e0a\u6d77\u5e02'}}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(MAP, 'CACHE', str(Path(tmp) / 'cache.json')), \
                    patch.object(MAP, 'open', legacy_open, create=True):
                MAP.save_cache(cache)
                self.assertEqual(cache, MAP.load_cache())


class WrongCityGuard(unittest.TestCase):
    def run_map(self, start):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = {'day': 'Day', 'slug': 'day', 'start': start, 'stops': [
                {'name': 'One', 'lat': 10.0, 'lon': 20.0}, {'name': 'Two', 'lat': 10.01, 'lon': 20.01}]}
            (root / 'in.json').write_text(json.dumps(spec))
            (root / 'cache.json').write_text(json.dumps({'hostel': {'lat': -30.0, 'lon': 100.0, 'display': 'Hostel'}}))
            err = io.StringIO()
            argv = ['itinerary-map.py', str(root / 'in.json'), '--outdir', tmp, '--no-network']
            with patch.object(MAP, 'CACHE', str(root / 'cache.json')), patch.object(sys, 'argv', argv), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                MAP.main()
            return err.getvalue(), (root / 'day-daysheet.md').read_text(encoding='utf-8')

    def test_geocoded_start_far_from_the_stops_is_kept_with_a_warning(self):
        err, sheet = self.run_map({'name': 'Hostel'})
        self.assertIn('start point Hostel', err)
        self.assertIn('stops from Hostel', sheet)
        self.assertIn('The start, Hostel, is', sheet)
        self.assertNotIn('Unresolved', sheet)

    def test_manual_start_is_trusted(self):
        err, sheet = self.run_map({'name': 'Hostel', 'lat': -30.0, 'lon': 100.0})
        self.assertEqual('', err)
        self.assertIn('stops from Hostel', sheet)


if __name__ == '__main__':
    unittest.main()
