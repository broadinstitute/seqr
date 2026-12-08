import { createSelector, createSelectorCreator, defaultMemoize } from 'reselect'
import uniqWith from 'lodash/uniqWith'

import {
  getProjectsByGuid,
  getFamiliesByGuid,
  getFamiliesGroupedByProjectGuid,
  getCurrentAnalysisGroupFamilyGuids,
  getLocusListsByGuid,
  getAnalysisGroupsGroupedByProjectGuid,
  getUser,
  getSearchFamiliesByHash,
  getGenesById,
  getSearchesByHash,
  getProjectDatasetTypes,
  getActiveDatasetsByFamily,
  getSortedIndividualsByFamily,
  getVariantsById,
} from 'redux/selectors'
import { getVariantMainGeneId, getVariantSummary, FAMILY_ANALYSIS_STATUS_LOOKUP } from 'shared/utils/constants'
import { compareObjects } from 'shared/utils/sortUtils'
import { compHetGene } from 'shared/components/panel/variants/VariantUtils'

export const getSearchContextIsLoading = state => state.searchContextLoading.isLoading
export const getMultiProjectSearchContextIsLoading = state => state.multiProjectSearchContextLoading.isLoading
export const getSavedSearchesByGuid = state => state.savedSearchesByGuid
export const getSavedSearchesIsLoading = state => state.savedSearchesLoading.isLoading
export const getSavedSearchesLoadingError = state => state.savedSearchesLoading.errorMessage
export const getFlattenCompoundHet = state => state.flattenCompoundHet
const getSearchedVariants = state => state.searchedVariants
export const getSearchedVariantsIsLoading = state => state.searchedVariantsLoading.isLoading
export const getSearchedVariantsErrorMessage = state => state.searchedVariantsLoading.errorMessage
export const getSearchGeneBreakdown = state => state.searchGeneBreakdown
export const getSearchGeneBreakdownLoading = state => state.searchGeneBreakdownLoading.isLoading
export const getSearchGeneBreakdownErrorMessage = state => state.searchGeneBreakdownLoading.errorMessage
export const getVariantSearchDisplay = state => state.variantSearchDisplay

const getCurrentSearchHash = (state, ownProps) => ownProps.match.params.searchHash

export const getCurrentSearchParams = createSelector(
  getSearchesByHash,
  getCurrentSearchHash,
  (searchesByHash, searchHash) => searchesByHash[searchHash],
)

export const getTotalVariantsCount = createSelector(
  getCurrentSearchParams,
  searchParams => (searchParams || {}).totalResults,
)

export const getSearchedVariantExportConfig = createSelector(
  getCurrentSearchHash,
  getCurrentSearchParams,
  getProjectsByGuid,
  (searchHash, searchParams, projectsByGuid) => {
    const { projectFamilies } = searchParams || {}
    if ((projectFamilies || []).some(
      ({ projectGuid }) => projectsByGuid[projectGuid]?.isDemo && !projectsByGuid[projectGuid].allUserDemo,
    )) {
      // Do not allow downloads for demo projects
      return null
    }
    return [{
      name: 'Variant Search Results',
      url: `/api/search/${searchHash}/download`,
    }]
  },
)

export const getInhertanceFilterMode = createSelector(
  getCurrentSearchParams,
  searchParams => (((searchParams || {}).search || {}).inheritance || {}).mode,
)

export const getProjectFamilies = createSelector(
  getFamiliesByGuid,
  getFamiliesGroupedByProjectGuid,
  getCurrentAnalysisGroupFamilyGuids,
  (familiesByGuid, familiesByProjectGuid, analysisGroupFamilyGuids) => (
    { projectGuid, familyGuids, familyGuid, analysisGroupGuid, searchHash, ...params },
  ) => {
    if (projectGuid && familyGuids) {
      return { projectGuid, familyGuids }
    }

    if (analysisGroupGuid) {
      return analysisGroupFamilyGuids ? {
        projectGuid,
        familyGuids: analysisGroupFamilyGuids,
      } : { projectGuid, analysisGroupGuid }
    }
    if (projectGuid) {
      const loadedProjectFamilies = familiesByProjectGuid[projectGuid]
      return {
        projectGuid,
        familyGuids: loadedProjectFamilies ? Object.keys(loadedProjectFamilies) : null,
      }
    }
    if (familyGuid || familyGuids) {
      const singleFamilyGuid = familyGuid || familyGuids[0]
      return {
        projectGuid: (familiesByGuid[singleFamilyGuid] || {}).projectGuid,
        familyGuids: [singleFamilyGuid],
      }
    }
    if (searchHash) {
      return { projectGuid, familyGuids, familyGuid, analysisGroupGuid, searchHash, ...params }
    }
    return null
  },
)

export const getMultiProjectFamilies = createSelector(
  (state, props) => props.match.params,
  getSearchFamiliesByHash,
  (params, searchFamiliesByHash) => ({
    projectFamilies: Object.entries(searchFamiliesByHash[params.familiesHash] || {}).map(
      ([projectGuid, familyGuids]) => ({ projectGuid, familyGuids }),
    ),
  }),
)

const createProjectFamiliesSelector = createSelectorCreator(
  defaultMemoize,
  (a, b) => ['projectGuid', 'familyGuids', 'familyGuid', 'analysisGroupGuid', 'searchHash'].every(k => a[k] === b[k]),
)

const getIntitialProjectFamilies = createProjectFamiliesSelector(
  (state, props) => props.match.params,
  getProjectFamilies,
  (params, getProjectFamiliesFunc) => getProjectFamiliesFunc(params),
)

export const getIntitialSearch = createSelector(
  getCurrentSearchHash,
  getCurrentSearchParams,
  getIntitialProjectFamilies,
  (previousSearchHash, searchParams, projectFamilies) => {
    if (searchParams) {
      return { ...searchParams, previousSearchHash }
    }

    return projectFamilies ? { projectFamilies: [projectFamilies], previousSearchHash } : null
  },
)

const createListEqualSelector = createSelectorCreator(
  defaultMemoize,
  (a, b) => (
    Array.isArray(a) ? (a.length === b.length && Object.entries(a).every(([i, val]) => val === b[i])) : a === b
  ),
)

const getSavedSearches = createSelector(
  getSavedSearchesByGuid,
  savedSearchesByGuid => Object.values(savedSearchesByGuid),
)

const createSavedSearchesSelector = createSelectorCreator(
  defaultMemoize,
  (a, b) => (
    a.length === b.length && Object.entries(a).every(
      ([i, val]) => val.savedSearchGuid === b[i].savedSearchGuid,
    )),
)

export const getSavedSearchOptions = createSavedSearchesSelector(
  getSavedSearches,
  (savedSearches) => {
    const savedSeachOptions = savedSearches.sort(compareObjects('name')).sort(compareObjects('order')).map(
      ({ name, savedSearchGuid, createdById }) => (
        { text: name, value: savedSearchGuid, category: createdById ? 'My Searches' : 'Default Searches' }
      ),
    )
    savedSeachOptions.push({ text: 'None', value: null, category: 'Default Searches', search: {} })
    return savedSeachOptions.sort(compareObjects('category'))
  },
)

export const getLocusListOptions = createListEqualSelector(
  (state, props) => props.projectFamilies,
  getProjectsByGuid,
  getLocusListsByGuid,
  (projectFamilies, projectsByGuid, locusListsByGuid) => {
    const projectsLocusListGuids = new Set((projectFamilies || []).reduce(
      (acc, { projectGuid }) => ((projectsByGuid[projectGuid] || {}).locusListGuids ?
        [...acc, ...projectsByGuid[projectGuid].locusListGuids] : acc), [],
    ))
    return Object.values(locusListsByGuid).map(({ locusListGuid, name, numEntries, isPublic, paLocusList }) => ({
      text: name,
      value: locusListGuid,
      key: locusListGuid,
      description: `${numEntries} Genes${paLocusList ? ' - PanelApp' : ''}`,
      icon: { name: isPublic ? 'users' : 'lock', size: 'small' },
      category: `${projectsLocusListGuids.has(locusListGuid) ? 'Project' : 'All'} Lists`,
      categoryRank: projectsLocusListGuids.has(locusListGuid) ? 0 : 1,
    })).sort(compareObjects('text')).sort(compareObjects('categoryRank'))
  },
)

export const getDatasetTypes = createSelector(
  (state, props) => props.projectFamilies,
  getProjectDatasetTypes,
  getActiveDatasetsByFamily,
  (projectFamilies, projectDatasetTypes, datasetsByFamily) => {
    const isSingleFamily = (projectFamilies || []).length === 1 && projectFamilies[0].familyGuids?.length === 1
    const datasetTypes = isSingleFamily ? [
      ...new Set((datasetsByFamily[projectFamilies[0].familyGuids[0]] || []).map(({ datasetType }) => datasetType)),
    ] : (
      projectFamilies || []
    ).reduce((acc, { projectGuid }) => new Set([
      ...acc, ...(projectDatasetTypes[projectGuid] || [])]), new Set())
    return [...datasetTypes].sort().join(',')
  },
)

export const getHasHgmdPermission = createSelector(
  getUser,
  (state, props) => props.projectFamilies,
  getProjectsByGuid,
  (user, projectFamilies, projectsByGuid) => user.isAnalyst || (projectFamilies || []).some(
    ({ projectGuid }) => (projectsByGuid[projectGuid] || {}).enableHgmd,
  ),
)

export const getFamilyOptions = createSelector(
  getFamiliesGroupedByProjectGuid,
  (state, props) => props.value.projectGuid,
  (familesGroupedByProjectGuid, projectGuid) => Object.values(familesGroupedByProjectGuid[projectGuid] || {}).map(
    ({ familyGuid, displayName, analysisStatus }) => ({
      value: familyGuid,
      text: displayName,
      analysisStatus,
      color: FAMILY_ANALYSIS_STATUS_LOOKUP[analysisStatus].color,
    }),
  ),
)

export const getAnalysisGroupOptions = createSelector(
  getAnalysisGroupsGroupedByProjectGuid,
  (state, props) => props.value.projectGuid,
  (analysisGroupsGroupedByProjectGuid, projectGuid) => Object.values({
    ...(analysisGroupsGroupedByProjectGuid[projectGuid] || {}),
    ...(analysisGroupsGroupedByProjectGuid.null || {}),
  }).map(group => ({ value: group.analysisGroupGuid, text: group.name, icon: group.criteria ? 'sync' : null })),
)

const isSameVariant = (a, b) => !Array.isArray(a) && !Array.isArray(b) && a.variantId === b.variantId

export const getDisplayVariants = createSelector(
  getFlattenCompoundHet,
  getSearchedVariants,
  getVariantsById,
  (flattenCompoundHet, searchedVariants, variantsById) => {
    const getVariant = variant => ({ ...variantsById[variant.variantId], ...variant })
    const displayVariants = (searchedVariants || []).map(
      variant => (Array.isArray(variant) ? variant.map(getVariant) : getVariant(variant)),
    )
    const shouldFlatten = Object.values(flattenCompoundHet || {}).some(val => val)
    if (!shouldFlatten) {
      return displayVariants
    }
    const flattened = flattenCompoundHet.all ? displayVariants.flat() : displayVariants.reduce((acc, variant) => (
      (Array.isArray(variant) && flattenCompoundHet[compHetGene(variant)]) ? [...acc, ...variant] : [...acc, variant]
    ), [])
    return uniqWith(flattened, isSameVariant).map((variant) => {
      const duplicates = flattened.filter(v => isSameVariant(v, variant))
      return duplicates.length > 1 ?
        { ...variant, familyGuids: [...new Set(duplicates.flatMap(v => v.familyGuids))].sort() } : variant
    })
  },
)

export const getSearchGeneBreakdownValues = createSelector(
  getSearchGeneBreakdown,
  (state, props) => props.searchHash,
  getFamiliesByGuid,
  getGenesById,
  getSearchesByHash,
  (geneBreakdowns, searchHash, familiesByGuid, genesById, searchesByHash) => Object.entries(
    geneBreakdowns[searchHash] || {},
  ).map(([geneId, counts]) => ({
    numVariants: counts.total,
    numFamilies: Object.keys(counts.families).length,
    families: Object.entries(counts.families).map(
      ([familyGuid, count]) => ({ family: familiesByGuid[familyGuid], count }),
    ),
    search: searchesByHash[searchHash].search,
    ...(genesById[geneId] || {
      geneId, geneSymbol: geneId, omimPhenotypes: [], constraints: {}, cnSensitivity: {}, sHet: {},
    }),
  })),
)

export const getVlmFamiliesByContactEmail = createSelector(
  getSortedIndividualsByFamily,
  (state, ownProps) => ownProps.variant,
  (individualsByFamily, variant) => (variant.lookupFamilyGuids || []).reduce((acc, familyGuid) => {
    const individual = individualsByFamily[familyGuid]?.[0]
    const contactEmail = individual?.projectGuid ? 'internal' : (individual?.vlmContactEmail || 'disabled')
    return { ...acc, [contactEmail]: [...(acc[contactEmail] || []), familyGuid] }
  }, {}),
)

export const getVlmDefaultContactEmails = createSelector(
  getVlmFamiliesByContactEmail,
  getGenesById,
  getUser,
  (state, ownProps) => ownProps.variant,
  (familiesByContactEmail, genesById, user, variant) => {
    const gene = genesById[getVariantMainGeneId(variant)]?.geneSymbol
    const subject = `${gene || variant.variantId} variant match in seqr`
    const defaultEmailContent = `harboring ${getVariantSummary(variant)} in ${gene || 'no genes'} (${window.location.href}).
    \n\nWe have identified the variant in a case with [replace with phenotype].
    \n\n[List your specific questions for the researcher here.]
    \n\nWe appreciate your assistance and look forward to hearing more from you.\n\nBest wishes,\n${user.displayName}`
    return Object.entries(familiesByContactEmail).reduce((acc, [to, familyGuids]) => ({
      ...acc,
      [to]: { to, subject, body: `Dear researcher,\n\nWe are interested in learning more about your ${familyGuids.length} cases in seqr ${defaultEmailContent}` },
    }), {})
  },
)
