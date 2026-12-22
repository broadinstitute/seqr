import React from 'react'
import { mount, configure } from 'enzyme'
import Adapter from '@wojtekmaj/enzyme-adapter-react-17'
import PhiWarningUploadField from './PhiWarningUploadField'

configure({ adapter: new Adapter() })

test('shows the upload only after the PHI warning is agreed to', () => {
  const wrapper = mount(
    <PhiWarningUploadField fileDescriptor="image" disclaimerDetail="either in the image itself or in the image metadata">
      <input type="file" />
    </PhiWarningUploadField>,
  )

  expect(wrapper.text()).toEqual([
    'seqr is not a HIPAA-compliant platform. By proceeding, I affirm that this image does not contain any ',
    'protected health information (PHI), either in the image itself or in the image metadataI Agree',
  ].join(''))
  expect(wrapper.find('input').exists()).toBe(false)

  wrapper.find('button').simulate('click')

  expect(wrapper.text()).not.toContain('HIPAA')
  expect(wrapper.find('input').exists()).toBe(true)
})
