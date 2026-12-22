import queryString from 'query-string'

import { HttpRequestHelper } from 'shared/utils/httpRequestHelper'

const redirectNext = () => {
  // Redirect to next page or home page
  const { next } = queryString.parse(window.location.search)
  window.location.href = `${window.location.origin}${/^\//.test(next) ? next : ''}`
}

// Data actions

export const login = values => () => new HttpRequestHelper('/api/login', redirectNext).post(values)

export const forgotPassword = values => () => new HttpRequestHelper(
  '/api/users/forgot_password',
  () => {},
).post(values)

export const setPassword = values => () => new HttpRequestHelper(
  `/api/users/${values.username}/set_password`,
  () => {
    // Redirect to home page
    window.location.href = window.location.origin
  },
).post(values)

export const updateUserPolicies = values => () => new HttpRequestHelper(
  '/api/users/update_policies', redirectNext,
).post(values)
