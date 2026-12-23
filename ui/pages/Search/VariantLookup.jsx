import React from 'react'
import { connect } from 'react-redux'
import PropTypes from 'prop-types'
import styled from 'styled-components'
import { Grid, Header, Icon, Label, Loader, Message, Popup, Table } from 'semantic-ui-react'

import { closeModal } from 'redux/utils/modalReducer'
import { RECEIVE_DATA } from 'redux/utils/reducerUtils'
import { navigateSavedHashedSearch } from 'redux/rootReducer'
import { getVlmEnabled } from 'redux/selectors'
import { QueryParamsEditor } from 'shared/components/QueryParamEditor'
import { VerticalSpacer } from 'shared/components/Spacers'
import StateDataLoader from 'shared/components/StateDataLoader'
import SendEmailButton from 'shared/components/buttons/SendEmailButton'
import ConfirmWrapper from 'shared/components/form/ConfirmWrapper'
import FormWrapper from 'shared/components/form/FormWrapper'
import { helpLabel, validators } from 'shared/components/form/FormHelpers'
import { BaseSemanticInput, InlineToggle, AlignedCheckboxGroup } from 'shared/components/form/Inputs'
import { AwesomeBarFormInput } from 'shared/components/page/AwesomeBar'
import FamilyReads from 'shared/components/panel/family/FamilyReads'
import FamilyVariantTags from 'shared/components/panel/variants/FamilyVariantTags'
import Variants, { Variant, StyledVariantRow } from 'shared/components/panel/variants/Variants'
import { FamilyVariantIndividuals } from 'shared/components/panel/variants/VariantIndividuals'
import {
  GENOME_VERSION_FIELD,
  GENOME_VERSION_37,
  GENOME_VERSION_38,
  GENE_SEARCH_FREQUENCIES,
  GROUPED_VEP_CONSEQUENCES,
  VEP_GROUP_NONSENSE,
  VEP_GROUP_ESSENTIAL_SPLICE_SITE,
  VEP_GROUP_FRAMESHIFT,
  VEP_GROUP_MISSENSE,
  VEP_GROUP_INFRAME,
  VEP_GROUP_SYNONYMOUS,
  VEP_GROUP_EXTENDED_SPLICE_SITE,
} from 'shared/utils/constants'
import { HttpRequestHelper } from 'shared/utils/httpRequestHelper'
import { snakecaseToTitlecase } from 'shared/utils/stringUtils'
import VlmMatchDetails from './components/VlmMatchDetails'
import { sendVlmContactEmail } from './reducers'
import { getVlmDefaultContactEmails, getVlmFamiliesByContactEmail, getSearchedVariantsIsLoading } from './selectors'

const LOOKUP_FIELDS = [
  {
    name: 'variantId',
    label: helpLabel('Variant ID', (
      <div>
        Variants should be represented as &nbsp;
        <i>chrom-pos-ref-alt</i>
        <br />
        For example, 4-88047328-C-T
      </div>
    )),
    inline: true,
    required: true,
    component: BaseSemanticInput,
    inputType: 'Input',
  },
  { required: true, ...GENOME_VERSION_FIELD },
  {
    name: 'homOnly',
    label: 'Homozygotes Only',
    labelHelp: 'Only return cases where at least one call is homozygous',
    component: InlineToggle,
    asFormInput: true,
    fullHeight: true,
    color: 'grey',
  },
  {
    name: 'affectedOnly',
    label: 'Affected Only',
    labelHelp: 'Only return cases where the variant is present for at least one affected individual',
    component: InlineToggle,
    asFormInput: true,
    fullHeight: true,
    color: 'grey',
  },
  {
    name: 'highQualityOnly',
    label: 'High Quality Only',
    labelHelp: 'Only return cases where the variant PASSed variant quality filters applied when the dataset was processed (typically VQSR or Hard Filters)',
    component: InlineToggle,
    asFormInput: true,
    fullHeight: true,
    color: 'grey',
  },
]

const validateAnnotations = (value, { search }) => (
  value || Object.values(search?.annotations || {}).some(val => val.length) ? undefined : 'At least one consequence filter is required'
)

const CONSEQUENCE_FIELDS = [
  VEP_GROUP_NONSENSE,
  VEP_GROUP_ESSENTIAL_SPLICE_SITE,
  VEP_GROUP_FRAMESHIFT,
  VEP_GROUP_MISSENSE,
  VEP_GROUP_INFRAME,
  VEP_GROUP_SYNONYMOUS,
  VEP_GROUP_EXTENDED_SPLICE_SITE,
].map((group, i) => ({
  name: `search.annotations.${group}`,
  component: AlignedCheckboxGroup,
  groupLabel: snakecaseToTitlecase(group),
  options: GROUPED_VEP_CONSEQUENCES[group],
  format: value => value || [],
  inline: true,
  validate: i === 0 ? validateAnnotations : undefined,
}))

const GENE_LOOKUP_FIELDS = [
  { validate: validators.required, ...GENOME_VERSION_FIELD, name: 'allGenomeProjectFamilies' },
  {
    name: 'search.locus.rawItems',
    label: 'Gene',
    control: AwesomeBarFormInput,
    categories: ['genes'],
    fluid: true,
    placeholder: 'Search for gene',
    validate: validators.required,
  },
  ...CONSEQUENCE_FIELDS,
]

const INITIAL_GENE_LOOKUP_VALUES = {
  includeNoAccessProjects: true,
  search: { freqs: GENE_SEARCH_FREQUENCIES },
}

const passThroughResponse = response => response

const VlmDetailsCell = styled(Table.Cell)`
  &&& {
    background: #f8fcff;
    padding-left: 40px;
  }
`

const VlmDetailsStatus = ({ vlmDetails, loading, error }) => {
  if (loading) {
    return <Loader active inline size="tiny" />
  }
  if (error) {
    return <Label size="small" color="red" content="Failed" />
  }
  if (!vlmDetails) {
    return 'Not loaded'
  }
  return vlmDetails.length ?
    <Label size="small" color="green" content={`${vlmDetails.length} case${vlmDetails.length === 1 ? '' : 's'}`} /> :
    <Label size="small" color="grey" content="No cases" />
}

VlmDetailsStatus.propTypes = {
  vlmDetails: PropTypes.arrayOf(PropTypes.object),
  loading: PropTypes.bool,
  error: PropTypes.string,
}

class VlmNodeRows extends React.PureComponent {

  static propTypes = {
    nodeId: PropTypes.string,
    nodeResults: PropTypes.object,
    query: PropTypes.object,
  }

  state = { showDetails: false, loading: false, error: null, vlmDetails: null }

  toggleDetails = () => {
    const { showDetails, loading, vlmDetails } = this.state
    this.setState({ showDetails: !showDetails })
    if (!showDetails && !loading && !vlmDetails) {
      this.loadDetails()
    }
  }

  loadDetails = () => {
    const { nodeId, query } = this.props
    this.setState({ loading: true, error: null })
    new HttpRequestHelper(`/api/vlm_lookup/${encodeURIComponent(nodeId)}/details`,
      ({ vlmDetails }) => this.setState({ loading: false, vlmDetails }),
      e => this.setState({ loading: false, error: e.message })).get(query)
  }

  render() {
    const { nodeId, nodeResults } = this.props
    const { showDetails, loading, error, vlmDetails } = this.state
    const results = Object.entries(nodeResults)
    return [
      ...results.map(([id, { url, counts }], i) => (
        <Table.Row key={id}>
          {i === 0 && (
            <Table.Cell collapsing rowSpan={results.length}>
              <Icon name="dropdown" link rotated={showDetails ? undefined : 'counterclockwise'} onClick={this.toggleDetails} />
              {nodeId}
            </Table.Cell>
          )}
          <Table.Cell className="ignored">
            <a target="_blank" href={url} rel="noreferrer"><b>{id}</b></a>
            {counts.Homozygous >= 0 && ` Hom=${counts.Homozygous}`}
            {counts.Heterozygous >= 0 && ` Het=${counts.Heterozygous}`}
          </Table.Cell>
          {i === 0 && (
            <Table.Cell collapsing rowSpan={results.length}>
              <VlmDetailsStatus vlmDetails={vlmDetails} loading={loading} error={error} />
            </Table.Cell>
          )}
        </Table.Row>
      )),
      showDetails && (
        <Table.Row key={`${nodeId}-details`}>
          <VlmDetailsCell colSpan={3} className="ignored">
            {loading && <Loader active inline content="Loading" />}
            {error && <Message error content={error} />}
            {vlmDetails && <VlmMatchDetails vlmDetails={vlmDetails} />}
          </VlmDetailsCell>
        </Table.Row>
      ),
    ]
  }

}

const VlmDisplay = ({ vlmMatches, query }) => (
  <Table definition>
    <Table.Body>
      {Object.entries(vlmMatches || {}).map(([nodeId, nodeResults]) => (
        <VlmNodeRows key={nodeId} nodeId={nodeId} nodeResults={nodeResults} query={query} />
      ))}
    </Table.Body>
  </Table>
)

VlmDisplay.propTypes = {
  vlmMatches: PropTypes.object,
  query: PropTypes.object,
}

const mapContactDispatchToProps = {
  onSubmit: sendVlmContactEmail,
}

const ContactButton = connect(null, mapContactDispatchToProps)(SendEmailButton)

const mapConfirmDispatchToProps = (dispatch, ownProps) => ({
  onCancel: () => dispatch(closeModal(`contactEmail-${ownProps.modalId}`)),
})

const ContactConfirm = connect(null, mapConfirmDispatchToProps)(ConfirmWrapper)

const CONTACT_CONFIRM = (
  <div>
    <Header content="Contacting a Data Owner" />
    <p>
      The Variant Lookup contact feature is intended for potentially relevant variant matches where additional
      information from the data owner could help assess the potential association for rare monogenic disease.
    </p>
    <p>
      Before reaching out, please review the information already available in seqr, including genotype, phenotype
      (available as HPO terms when hovering over the genotype, if provided by the data owner), variant quality
      metrics, in silico predictions, and allele frequency.
    </p>
    <p>
      Please avoid contacting data owners about variants with benign characteristics. Use this feature thoughtfully
      to ensure that outreach is purposeful and that the feature remains useful and sustainable for the community.
    </p>
    <p>
      By proceeding, you confirm that you have reviewed the available variant-level information.
    </p>
  </div>
)

const liftoverGenomeVersion = genomeVersion => (
  genomeVersion === GENOME_VERSION_37 ? GENOME_VERSION_38 : GENOME_VERSION_37
)

const LookupFamilyLayout = ({ topContent, bottomContent, hasLiftover, genomeVersion, children, ...buttonProps }) => (
  <StyledVariantRow>
    {topContent}
    <Grid.Column width={4}>
      <Label
        content={`GRCh${hasLiftover ? liftoverGenomeVersion(genomeVersion) : genomeVersion}`}
        basic
        color={hasLiftover ? 'orange' : 'green'}
      />
      <ContactButton
        formContainer={<ContactConfirm content={CONTACT_CONFIRM} buttonText="Proceed" modalId={buttonProps.modalId} />}
        {...buttonProps}
      />
    </Grid.Column>
    <Grid.Column width={12}>
      {children}
    </Grid.Column>
    {bottomContent}
  </StyledVariantRow>
)

LookupFamilyLayout.propTypes = {
  topContent: PropTypes.node,
  bottomContent: PropTypes.node,
  children: PropTypes.node,
  hasLiftover: PropTypes.bool,
  genomeVersion: PropTypes.string,
}

const InternalFamily = ({ familyGuid, variant, reads, showReads }) => (
  <LookupFamilyLayout
    topContent={(
      <Grid.Column width={16}>
        <FamilyVariantTags familyGuid={familyGuid} variant={variant} linkToSavedVariants />
      </Grid.Column>
    )}
    bottomContent={<Grid.Column width={16}>{reads}</Grid.Column>}
    hasLiftover={variant.liftedFamilyGuids?.includes(familyGuid)}
    genomeVersion={variant.genomeVersion}
  >
    <FamilyVariantIndividuals familyGuid={familyGuid} variant={variant} />
    {showReads}
  </LookupFamilyLayout>
)

InternalFamily.propTypes = {
  familyGuid: PropTypes.string.isRequired,
  variant: PropTypes.object.isRequired,
  reads: PropTypes.object,
  showReads: PropTypes.object,
}

const ExternalFamily = ({ familyGuid, variant }) => {
  const { discoveryTagFamilies = [], excludedTagFamilies = [] } = variant
  const tags = []
  if (discoveryTagFamilies.includes(familyGuid)) {
    tags.push({ color: 'teal', content: 'Discovery Variant' })
  }
  if (excludedTagFamilies.includes(familyGuid)) {
    tags.push({ color: 'grey', content: 'Excluded' })
  }
  return (
    <Grid.Row>
      {tags.length > 0 && (
        <Grid.Column width={16}>
          {tags.map(tag => <Label key={tag.content} size="small" horizontal {...tag} />)}
          <VerticalSpacer height={5} />
        </Grid.Column>
      )}
      <Grid.Column width={16}>
        <FamilyVariantIndividuals familyGuid={familyGuid} variant={variant} />
      </Grid.Column>
    </Grid.Row>
  )
}

ExternalFamily.propTypes = {
  familyGuid: PropTypes.string,
  variant: PropTypes.object,
}

const BaseLookupVariant = ({ variant, familiesByContactEmail, vlmDefaultContactEmails }) => {
  const { internal, disabled, ...familiesByContact } = familiesByContactEmail
  return (
    <Grid stackable divided="vertically">
      <Variant variant={variant} />
      {(internal || []).map(familyGuid => (
        <FamilyReads key={familyGuid} layout={InternalFamily} familyGuid={familyGuid} variant={variant} />
      ))}
      {Object.entries(familiesByContact).map(([contactEmail, families]) => (
        <LookupFamilyLayout
          key={contactEmail}
          defaultEmail={vlmDefaultContactEmails[contactEmail]}
          modalId={contactEmail}
          hasLiftover={(variant.liftedFamilyGuids || []).some(familyGuid => families.includes(familyGuid))}
          genomeVersion={variant.genomeVersion}
        >
          <Grid stackable divided="vertically">
            {families.map(familyGuid => (
              <ExternalFamily key={familyGuid} familyGuid={familyGuid} variant={variant} />
            ))}
          </Grid>
        </LookupFamilyLayout>
      ))}
      {(disabled || []).map(familyGuid => (
        <LookupFamilyLayout
          key={familyGuid}
          defaultEmail={vlmDefaultContactEmails.disabled}
          disabled
          buttonText="Contact Opted Out"
          hasLiftover={variant.liftedFamilyGuids?.includes(familyGuid)}
          genomeVersion={variant.genomeVersion}
        >
          <ExternalFamily familyGuid={familyGuid} variant={variant} />
        </LookupFamilyLayout>
      ))}
    </Grid>
  )
}

BaseLookupVariant.propTypes = {
  variant: PropTypes.object,
  familiesByContactEmail: PropTypes.object,
  vlmDefaultContactEmails: PropTypes.object,
}

const mapVariantStateToProps = (state, ownProps) => ({
  familiesByContactEmail: getVlmFamiliesByContactEmail(state, ownProps),
  vlmDefaultContactEmails: getVlmDefaultContactEmails(state, ownProps),
})

const LookupVariant = connect(mapVariantStateToProps)(BaseLookupVariant)

const VariantDisplay = ({ variantsById }) => {
  const variants = Object.values(variantsById || {})
  return variants[0]?.lookupFamilyGuids ?
    <LookupVariant variant={variants[0]} /> :
    <Variants variants={variants} />
}

VariantDisplay.propTypes = {
  variantsById: PropTypes.object,
}

const onQueryParamSubmit = (updateQueryParams, data) => {
  updateQueryParams(data)
  return Promise.resolve()
}

const VlmColumn = styled(Grid.Column)`
  max-width: 1400px;
  overflow-x: auto;
`

const BaseVariantLookupResults = ({ queryParams, receiveData, vlmEnabled }) => ([
  ...(vlmEnabled ? [(
    <Grid.Row key="vlm">
      <VlmColumn width={16}>
        <Header size="large" textAlign="center" content="External Variant-Level Matching (VLM)" />
        <StateDataLoader
          url={queryParams.variantId && '/api/vlm_lookup'}
          query={queryParams}
          parseResponse={passThroughResponse}
          childComponent={VlmDisplay}
        />
      </VlmColumn>
    </Grid.Row>
  ), (
    <Grid.Row key="internal_header">
      <Grid.Column width={6} textAlign="right" verticalAlign="middle">
        <Header size="large" content="Internal seqr Variants" />
      </Grid.Column>
      <Grid.Column width={10} />
    </Grid.Row>
  )] : []), (
    <Grid.Row key="results">
      <Grid.Column width={16}>
        <StateDataLoader
          url={queryParams.variantId && '/api/variant_lookup'}
          query={queryParams}
          parseResponse={receiveData}
          childComponent={VariantDisplay}
        />
      </Grid.Column>
    </Grid.Row>
  ),
])

BaseVariantLookupResults.propTypes = {
  receiveData: PropTypes.func,
  queryParams: PropTypes.object,
  vlmEnabled: PropTypes.bool,
}

const mapResultsStateToProps = state => ({
  vlmEnabled: getVlmEnabled(state),
})

const mapResultsDispatchToProps = dispatch => ({
  receiveData: (updatesById) => {
    dispatch({ type: RECEIVE_DATA, updatesById })
    return updatesById
  },
})

const VariantLookupResults = connect(mapResultsStateToProps, mapResultsDispatchToProps)(BaseVariantLookupResults)

const LOOKUP_HEADER = { content: 'Lookup Variant' }
const GENE_LOOKUP_HEADER = {
  content: 'Lookup Variants in Gene',
  subheader: (
    <Header.Subheader>
      Lookup up all rare variants in seqr in a given gene, regardless of whether or not they are in your
      projects.
      <br />
      Variants are only returned if they have a gnomAD Allele Frequency &lt; 3%
      and have a seqr global Allele Count &lt; 3000.
      <br />
      For more granular control over the returned variants, we recommend using the main Search page instead of this
      lookup &nbsp;
      <Popup
        trigger={<Icon name="question circle outline" />}
        content={
          'On the Search page, select your desired genome build in the "Include All Projects" section, select the ' +
          '"Include External Projects" checkbox next to it, and enter your gene of interest in the "Location" search ' +
          'box along with your other desired search filters.'
        }
        hoverable
      />
      <br />

      <br />

    </Header.Subheader>
  ),
}

const BaseVariantLookup = ({ match, formProps, onSubmit, ...props }) => (
  <Grid divided="vertically" centered>
    <Grid.Row>
      <Grid.Column width={16}>
        <Header />
        <Header textAlign="center" {...(match.params.gene ? GENE_LOOKUP_HEADER : LOOKUP_HEADER)} />
      </Grid.Column>
    </Grid.Row>
    <Grid.Row>
      <Grid.Column width={match.params.gene ? 1 : 4} />
      <Grid.Column width={match.params.gene ? 14 : 8}>
        <FormWrapper
          {...formProps}
          onSubmit={onSubmit}
          noModal
          verticalAlign="top"
        />
      </Grid.Column>
      <Grid.Column width={match.params.gene ? 1 : 4} />
    </Grid.Row>
    {!match.params.gene && <VariantLookupResults {...props} />}
  </Grid>
)

BaseVariantLookup.propTypes = {
  match: PropTypes.object,
  formProps: PropTypes.object,
  onSubmit: PropTypes.func,
}

const mapStateToProps = (state, ownProps) => ({
  formProps: ownProps.match.params.gene ? {
    showErrorPanel: true,
    loading: getSearchedVariantsIsLoading(state),
    initialValues: INITIAL_GENE_LOOKUP_VALUES,
    fields: GENE_LOOKUP_FIELDS,
  } : {
    fields: LOOKUP_FIELDS,
    initialValues: ownProps.queryParams,
  },
})

const mapDispatchToProps = (dispatch, ownProps) => ({
  onSubmit: data => (ownProps.match.params.gene ?
    dispatch(navigateSavedHashedSearch(data)) :
    onQueryParamSubmit(ownProps.updateQueryParams, data)
  ),
})

const VariantLookup = connect(mapStateToProps, mapDispatchToProps)(BaseVariantLookup)

export default props => (
  <QueryParamsEditor {...props}>
    <VariantLookup />
  </QueryParamsEditor>
)
