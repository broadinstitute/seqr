import React from 'react'
import { Button, Segment } from 'semantic-ui-react'

type ConfirmWrapperProps = {
  children?: React.ReactNode
  content: React.ReactNode
  buttonText?: string
  onCancel?: () => void
}

class ConfirmWrapper extends React.PureComponent<ConfirmWrapperProps, { confirmed: boolean }> {

  state = { confirmed: false }

  confirm = () => {
    this.setState({ confirmed: true })
  }

  render() {
    const { confirmed } = this.state
    const { children, content, buttonText = 'I Agree', onCancel } = this.props
    return confirmed ? children : (
      <Segment basic compact textAlign="center" size="large">
        {content}
        <br />
        <br />
        <Button primary floated="right" content={buttonText} onClick={this.confirm} />
        {onCancel && <Button floated="right" content="Cancel" onClick={onCancel} />}
      </Segment>
    )
  }

}

export default ConfirmWrapper
