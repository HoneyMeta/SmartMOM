"""Inspection templates: recount "检测项数" (insp_template.n_items) (2.0.3). Templates written by the template import - Excel
or an industry template - never had their item count updated, so the list showed 0. The import now recounts when it finishes
(impl/importers.py _tpl_finish); this fixes existing databases once, together with the per-operation item count insp_freq.n_items.
Plain recounts: running it again changes nothing."""
TITLE = 'Inspection templates: recount items left at 0 by template imports'


def up(op):
    if op.has_column('insp_template', 'n_items') and op.has_table('insp_item'):
        op.execute('UPDATE insp_template SET n_items = (SELECT COUNT(*) FROM insp_item WHERE insp_item.template = insp_template.id)',
                   desc='insp_template.n_items = items per template')
    if op.has_column('insp_freq', 'n_items') and op.has_column('insp_freq', 'process') and op.has_column('insp_template', 'process'):
        op.execute('UPDATE insp_freq SET n_items = (SELECT COUNT(*) FROM insp_item JOIN insp_template ON insp_template.id = insp_item.template'
                   ' WHERE insp_template.process = insp_freq.process) WHERE process IS NOT NULL',
                   desc='insp_freq.n_items = items of the templates of its operation')
