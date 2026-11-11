#!/usr/bin/python3

"""Check which ModelCIF data items are not supported by python-modelcif.

   Data items that python-modelcif does not support are silently dropped on
   a read+write cycle. To find them, this script builds a modelcif.System
   containing dummy data, such that every dumper that outputs a ModelCIF
   (`ma_`) category or keyword is called and generates output, writes it
   to a file, and then validates that file against the ModelCIF dictionary,
   warning about every optional category or keyword containing `ma_` that
   is not present in the file.

   The script also checks that the dummy data really does exercise every
   dumper, so that a gap in the dummy data is not mistaken for an
   unsupported data item.

   This should be periodically rerun in case the dictionary is updated.
   It requires a version of python-ihm whose Dictionary.validate method
   supports the warn_missing_category and warn_missing_keyword arguments.
"""

import datetime
import inspect
import io
import re
import sys
import urllib.request
import warnings

import ihm
import ihm.dictionary
import modelcif
import modelcif.alignment
import modelcif.associated
import modelcif.data
import modelcif.descriptor
import modelcif.dumper
import modelcif.model
import modelcif.protocol
import modelcif.qa_metric
import modelcif.reference

DICTIONARY = ('https://raw.githubusercontent.com/ihmwg/ModelCIF/master/dist/'
              'mmcif_ma.dic')

# String literals in dumper source code that name a ModelCIF category
# (starting with an underscore) or keyword
MA_LITERAL = re.compile(r"""["'](_?(?:[a-z0-9_]*_)?ma_[a-z0-9_]*)["']""")

# Category or keyword names that contain `ma_` as a word (so that names
# such as cell.angle_gamma_esd are not matched)
MA_NAME = re.compile(r'(^|_)ma_')

EX_CATEGORIES = frozenset()

EX_KEYWORDS = frozenset(
    # Don't complain about missing deprecated keywords
    (('ma_model_list', 'model_id'), ('ma_model_list', 'model_group_id'),
     ('ma_model_list', 'model_group_name')))


def is_ma_category(name):
    """Return True iff the given category is a ModelCIF category that we
       should warn about if it is missing"""
    if name in EX_CATEGORIES:
        return False
    return MA_NAME.search(name) is not None


def is_ma_keyword(cat_name, key_name):
    """Return True iff the given keyword is a ModelCIF keyword that we should
       warn about if it is missing"""
    if (cat_name, key_name) in EX_KEYWORDS:
        return False
    return is_ma_category(cat_name) or MA_NAME.search(key_name) is not None


class CustomTargetReference(modelcif.reference.TargetReference):
    """Custom sequence database"""


class CustomTemplateReference(modelcif.reference.TemplateReference):
    """Custom structure database"""


class CustomIdentity(modelcif.alignment.Identity):
    """Custom sequence identity denominator"""


class CustomScore(modelcif.alignment.Score):
    """Custom alignment score"""
    other_details = "Custom alignment score"


class CustomAlignment(modelcif.alignment.Local,
                      modelcif.alignment.AlignmentType):
    """Custom alignment type"""
    other_details = "Custom alignment type"


class PairwiseAlignment(modelcif.alignment.Global,
                        modelcif.alignment.Pairwise):
    pass


class CustomModel(modelcif.model.Model):
    """Custom model type"""


class CustomMetricType(modelcif.qa_metric.MetricType):
    """Custom metric type"""


def make_system():
    """Make a modelcif.System containing enough dummy data that every dumper
       that outputs ModelCIF categories or keywords is called and generates
       output."""
    system = modelcif.System(
        title='Dummy system', id='dummy',
        database=modelcif.Database(id='PDB', code='1abc'),
        model_details='Dummy model details')

    citation = ihm.Citation(pmid='1234', title='Dummy', journal='J Dummy',
                            volume=1, page_range=(1, 10), year=2026,
                            authors=['Doe J'], doi='10.1/dummy')
    system.citations.append(citation)

    # Software, including a group with parameters of every supported type
    software = modelcif.Software(
        name='dummy', classification='model building',
        description='Dummy software', location='https://example.org',
        type='program', version='1.0', citation=citation)
    other_software = modelcif.Software(
        name='other', classification='other', description='Other software',
        location='https://example.org/other', type='package', version='2.0')
    params = [modelcif.SoftwareParameter('int', 1, description='An int'),
              modelcif.SoftwareParameter('float', 1.0),
              modelcif.SoftwareParameter('str', 'foo'),
              modelcif.SoftwareParameter('bool', True),
              modelcif.SoftwareParameter('ints', [1, 2]),
              modelcif.SoftwareParameter('floats', [1.0, 2.0])]
    software_group = modelcif.SoftwareGroup(
        (modelcif.SoftwareWithParameters(software, params), other_software))

    # Target entities, with references to sequence databases
    uniprot = modelcif.reference.UniProt(
        code='DUMMY_HUMAN', accession='P12345', isoform='P12345-2',
        ncbi_taxonomy_id='9606', organism_scientific='Homo sapiens',
        sequence_version_date=datetime.date(2020, 1, 1),
        sequence_crc64='A1B2C3D4E5F6A7B8', sequence='MACDEFGHIKL',
        is_primary=True)
    uniprot.alignments.append(modelcif.reference.Alignment(
        db_begin=2, db_end=11))
    custom_ref = CustomTargetReference(
        code='dummy', accession='dummy1', sequence='ACDEFGHIKL',
        is_primary=False)
    protein = modelcif.Entity('ACDEFGHIKL', description='Protein',
                              references=[uniprot, custom_ref])

    # Ligand, described by locally-defined chemical component
    heme_comp = ihm.NonPolymerChemComp(
        'HEM', name='heme', formula='C34 H32 Fe N4 O4',
        descriptors=[modelcif.descriptor.IUPACName(
            'heme', details='Dummy descriptor', software=software)])
    heme = modelcif.Entity([heme_comp], description='Heme')

    # Templates: polymer and ligand from a database, plus a custom template
    template_e = modelcif.Entity('ACDEFGHIKM', description='Template')
    transform = modelcif.Transformation(
        rot_matrix=[[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]],
        tr_vector=[1., 2., 3.])
    pdb_ref = modelcif.reference.PDB(
        '1xyz', db_version_date=datetime.date(2021, 1, 1))
    template = modelcif.Template(
        entity=template_e, asym_id='A', model_num=1,
        transformation=transform, name='Polymer template',
        references=[pdb_ref, CustomTemplateReference('dummy2')],
        strand_id='X', entity_id='1')
    ligand_template = modelcif.Template(
        entity=heme, asym_id='B', model_num=1,
        transformation=modelcif.Transformation.identity(),
        name='Ligand template', references=[pdb_ref], entity_id='2')
    custom_template = modelcif.CustomTemplate(
        entity=template_e, asym_id='C', model_num=1,
        transformation=modelcif.Transformation.identity(),
        name='Custom template', strand_id='Y', entity_id='1',
        details='Custom template details')
    custom_template.atoms.append(modelcif.TemplateAtom(
        seq_id=1, atom_id='CA', type_symbol='C', x=1., y=2., z=3.,
        biso=4., occupancy=1., charge=0, auth_seq_id=1, auth_atom_id='CA',
        auth_comp_id='ALA'))

    # Asyms, including a ligand modeled from a template
    asym_a = modelcif.AsymUnit(protein, details='Chain A', id='A')
    asym_b = modelcif.AsymUnit(protein, details='Chain B', id='B')
    asym_l = modelcif.NonPolymerFromTemplate(
        template=ligand_template, explicit=True, details='Heme ligand',
        id='L')
    assembly = modelcif.Assembly((asym_a, asym_b, asym_l), name='Assembly')

    # Alignments of every type and mode, with custom identities and scores
    pair1 = modelcif.alignment.Pair(
        template=template.segment('ACDEFGHIKM', 1, 10),
        target=asym_a.segment('ACDEFGHIKL', 1, 10),
        identity=modelcif.alignment.ShorterSequenceIdentity(90.),
        score=modelcif.alignment.BLASTEValue(1e-15))
    pair2 = modelcif.alignment.Pair(
        template=custom_template.segment('ACDEFGHIKM', 1, 10),
        target=asym_b.segment('ACDEFGHIKL', 1, 10),
        identity=CustomIdentity(90.), score=CustomScore(5.))
    alignment = PairwiseAlignment(name='Pairwise alignment', pairs=[pair1],
                                  software=software_group)
    custom_alignment = CustomAlignment(name='Custom alignment',
                                       pairs=[pair2], software=software)
    system.alignments.extend((alignment, custom_alignment))
    # Template segment not used in any alignment
    system.template_segments.append(template.segment('ACDEF', 1, 5))

    # Other input data
    ref_db = modelcif.ReferenceDatabase(
        name='UniRef90', url='https://example.org/uniref90',
        version='2020_01', release_date=datetime.date(2020, 1, 1))
    other_data = modelcif.data.Data(name='Other data',
                                    details='Other data details')

    # Model with atoms and every type of QA metric
    model = CustomModel(assembly=assembly, name='Dummy model')
    for asym in (asym_a, asym_b):
        for seq_id in (1, 2):
            model.add_atom(modelcif.model.Atom(
                asym_unit=asym, seq_id=seq_id, atom_id='CA',
                type_symbol='C', x=1., y=2., z=3.))
    model.add_atom(modelcif.model.Atom(
        asym_unit=asym_l, seq_id=None, atom_id='FE', type_symbol='FE',
        x=1., y=2., z=3., het=True))

    class GlobalScore(modelcif.qa_metric.Global, CustomMetricType):
        """Global score"""
        software = None

    class LocalScore(modelcif.qa_metric.Local, modelcif.qa_metric.PLDDT):
        """Local score"""
        software = None

    class PairScore(modelcif.qa_metric.LocalPairwise,
                    modelcif.qa_metric.PAE):
        """Pairwise score"""
        software = None

    class FeatureScore(modelcif.qa_metric.Feature,
                       modelcif.qa_metric.Distance):
        """Feature score"""
        software = None

    class FeaturePairScore(modelcif.qa_metric.FeaturePairwise,
                           modelcif.qa_metric.Distance):
        """Feature pairwise score"""
        software = None

    class DihedralScore(modelcif.qa_metric.Dihedral,
                        modelcif.qa_metric.Energy):
        """Dihedral score"""
        software = None

    GlobalScore.software = software_group
    LocalScore.software = software

    atom_feature = modelcif.AtomFeature([1], details='Atom feature')
    residue_feature = modelcif.PolyResidueFeature(
        [asym_a.residue(1), asym_a.residue(2)], details='Residue feature')
    instance_feature = modelcif.EntityInstanceFeature(
        [asym_l], details='Instance feature')
    model.qa_metrics.extend((
        GlobalScore(1.),
        LocalScore(asym_a.residue(1), 2.),
        PairScore(asym_a.residue(1), asym_b.residue(2), 3.),
        FeatureScore(atom_feature, 4.),
        FeaturePairScore(residue_feature, instance_feature, 5.),
        DihedralScore(1, 2, 3, 4, 6., quality='relaxed',
                      smarts_pattern='CCCC')))

    system.model_groups.append(modelcif.model.ModelGroup(
        [model], name='All models', details='All dummy models'))

    # Protocol consuming and generating each kind of data
    protocol = modelcif.protocol.Protocol()
    protocol.steps.append(modelcif.protocol.TemplateSearchStep(
        name='Template search', details='Search details',
        software=software, input_data=modelcif.data.DataGroup(
            (protein, ref_db)),
        output_data=modelcif.data.DataGroup((template, ligand_template))))
    protocol.steps.append(modelcif.protocol.ModelingStep(
        name='Modeling', details='Modeling details', software=software_group,
        input_data=modelcif.data.DataGroup(
            (alignment, custom_alignment, custom_template, other_data)),
        output_data=model))
    system.protocols.append(protocol)

    # Associated files, including an archive
    scores_file = modelcif.associated.QAMetricsFile(
        'scores.cif', details='QA scores', data=model)
    archive = modelcif.associated.ZipFile(
        'archive.zip', details='Archive', files=[scores_file],
        data=other_data)
    extra_file = modelcif.associated.File(
        'extra.txt', details='Extra file', data=other_data)
    system.repositories.append(modelcif.associated.Repository(
        url_root='https://example.org/files', files=[archive, extra_file]))

    return system


def _normalize_keyword(key):
    """Get a canonical name for a keyword, as loops declare keywords
       such as rot_matrix[1][1] while dumpers write them as rot_matrix11"""
    return key.lower().replace('[', '').replace(']', '')


class RecordingCategoryWriter:
    """Pass through to a real loop or category writer, recording what
       was written"""
    def __init__(self, base, category, recorder):
        self._base = base
        self._category = category
        self._recorder = recorder

    def write(self, **kwargs):
        self._recorder.record(self._category, kwargs)
        self._base.write(**kwargs)

    def __enter__(self):
        self._base.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._base.__exit__(exc_type, exc_value, traceback)


class RecordingWriter:
    """Pass through to a real writer, recording which categories and
       keywords were written, and by which dumper"""
    def __init__(self, base):
        self._base = base
        self.dumper = None
        # Map from dumper class name to set of categories written
        self.categories_by_dumper = {}
        # Map from category name to set of keywords given a value
        self.keywords = {}
        # Map from category name to set of keywords declared by loops
        self.loop_keywords = {}

    def record(self, category, kwargs):
        category = category.lower()
        self.categories_by_dumper.setdefault(self.dumper, set()).add(category)
        self.keywords.setdefault(category, set()).update(
            _normalize_keyword(k) for k, v in kwargs.items() if v is not None)

    def category(self, category):
        return RecordingCategoryWriter(self._base.category(category),
                                       category, self)

    def loop(self, category, keys):
        self.loop_keywords.setdefault(category.lower(), set()).update(
            _normalize_keyword(k) for k in keys)
        return RecordingCategoryWriter(self._base.loop(category, keys),
                                       category, self)

    def __getattr__(self, name):
        return getattr(self._base, name)


class RecordingVariant(modelcif.dumper.ModelCIFVariant):
    """Write standard ModelCIF output, recording what each dumper writes"""
    writer = None

    def get_dumpers(self):
        dumpers = super().get_dumpers()
        for d in dumpers:
            self._wrap_dump(d)
        return dumpers

    def _wrap_dump(self, dumper):
        orig_dump = dumper.dump

        def dump(system, writer):
            writer.dumper = type(dumper).__name__
            orig_dump(system, writer)
        dumper.dump = dump

    def get_system_writer(self, system, writer_class, writer):
        self.writer = RecordingWriter(
            super().get_system_writer(system, writer_class, writer))
        return self.writer


def get_ma_literals(cls):
    """Get all ModelCIF categories and keywords named in the source code of
       the given dumper class (and its base classes)"""
    src = ''.join(inspect.getsource(c) for c in cls.__mro__
                  if c not in (ihm.dumper.Dumper, object))
    return set(MA_LITERAL.findall(src))


def check_coverage(variant, recorder):
    """Check that every dumper that outputs ModelCIF categories or keywords
       was called and generated that output, and that every keyword in
       each ModelCIF loop was given a value. Return a list of problems."""
    problems = []
    written_keys = set()
    for cat, keys in recorder.keywords.items():
        written_keys.update(keys)
    for dumper in variant.get_dumpers():
        cls = type(dumper)
        literals = get_ma_literals(cls)
        if not literals:
            continue
        name = cls.__name__
        if not recorder.categories_by_dumper.get(name):
            problems.append("%s generated no output" % name)
        for lit in sorted(literals):
            if lit.startswith('_'):
                cat = lit.lower()
                if cat not in recorder.keywords:
                    problems.append("%s did not write category %s"
                                    % (name, lit))
                    continue
                for key in sorted(recorder.loop_keywords.get(cat, ())
                                  - recorder.keywords[cat]):
                    problems.append("%s did not write a value for %s.%s"
                                    % (name, lit, key))
            elif lit not in written_keys:
                problems.append("%s did not write a value for keyword %s"
                                % (name, lit))
    return problems


def read_dictionary():
    with urllib.request.urlopen(DICTIONARY) as fh:
        return ihm.dictionary.read(fh)


def main():
    with warnings.catch_warnings():
        # Don't warn about deprecated arguments used by the dummy data
        warnings.simplefilter("ignore")
        system = make_system()
    variant = RecordingVariant()
    fh = io.StringIO()
    modelcif.dumper.write(fh, [system], variant=variant)

    problems = check_coverage(variant, variant.writer)
    if problems:
        print("The dummy data does not exercise every ModelCIF dumper, so "
              "the results below may be incomplete:\n  "
              + "\n  ".join(problems) + "\n")

    d = read_dictionary()
    fh.seek(0)
    valid = True
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always", ihm.dictionary.ValidatorWarning)
        try:
            d.validate(fh, warn_missing_category=is_ma_category,
                       warn_missing_keyword=is_ma_keyword)
        except ihm.dictionary.ValidatorError as exc:
            valid = False
            print("The dummy output failed to validate:\n%s\n" % exc)
    missing = []
    for x in w:
        if issubclass(x.category, ihm.dictionary.ValidatorWarning):
            missing.append(str(x.message))
        else:
            # Pass through any other warnings
            warnings.showwarning(x.message, x.category, x.filename, x.lineno)
    if missing:
        print("The following ModelCIF data items are not supported by "
              "python-modelcif:\n  " + "\n  ".join(missing))
    else:
        print("All ModelCIF data items are supported by python-modelcif.")
    return 0 if valid and not problems and not missing else 1


if __name__ == '__main__':
    sys.exit(main())
