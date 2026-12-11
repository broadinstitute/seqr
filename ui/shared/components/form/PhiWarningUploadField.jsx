import React from 'react'
import PropTypes from 'prop-types'

import ConfirmWrapper from './ConfirmWrapper'

const PhiWarningUploadField = React.memo(({ children, fileDescriptor, disclaimerDetail }) => (
  <ConfirmWrapper
    content={(
      <span>
        <i>seqr </i>
        is not a HIPAA-compliant platform. By proceeding, I affirm that this&nbsp;
        {fileDescriptor}
        &nbsp;does not contain any protected health information (PHI),&nbsp;
        {disclaimerDetail}
      </span>
    )}
  >
    {children}
  </ConfirmWrapper>
))

PhiWarningUploadField.propTypes = {
  children: PropTypes.node,
  fileDescriptor: PropTypes.string,
  disclaimerDetail: PropTypes.string,
}

export default PhiWarningUploadField
