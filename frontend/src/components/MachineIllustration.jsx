import photo from '../assets/fanuc-roboshot.png'
import './MachineIllustration.css'

// The picture of a machine that has no photo of its own (PNG with a transparent background).
export default function MachineIllustration() {
  return <img className="machine-illustration" src={photo} alt="" />
}
