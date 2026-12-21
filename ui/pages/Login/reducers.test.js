import { login, updateUserPolicies } from './reducers'

const ORIGIN = 'https://seqr.broadinstitute.org'

const redirectedUrl = (action, next) => {
  delete window.location
  window.location = { origin: ORIGIN, search: `?next=${encodeURIComponent(next)}`, href: `${ORIGIN}/login` }
  return action({})().then(() => new URL(window.location.href))
}

const ACTIONS = [['login', login], ['updateUserPolicies', updateUserPolicies]]

ACTIONS.forEach(([name, action]) => {
  test(`${name} redirects to the next page`, async () => {
    const url = await redirectedUrl(action, '/project/R0001/project_page')
    expect(url.href).toEqual(`${ORIGIN}/project/R0001/project_page`)
  })

  test.each(['@example.com', '.example.com', '//example.com'])(`${name} with next %s stays on seqr`, async (next) => {
    const url = await redirectedUrl(action, next)
    expect(url.origin).toEqual(ORIGIN)
  })
})
